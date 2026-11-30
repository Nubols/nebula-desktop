//! Windows WSL preparation. Managed selection imports/updates Nebula's image;
//! existing selection validates the chosen distro without managing its lifecycle.
//! Workspace and managed-provider data live outside the disposable managed disk.
//! Missing WSL is handled separately by the install_wsl command.

// Only the Windows build calls these; other builds compile them for the tests.
#![cfg_attr(not(windows), allow(dead_code))]



pub const DISTRO: &str = "Nebula";
pub const WSL_MISSING_PREFIX: &str = "WSL_MISSING: ";



/// The active environment selected at startup; legacy override/default before preparation.
pub fn active_distro() -> String { super::wsl_environment::distro() }
pub fn active_user() -> Option<String> { super::wsl_environment::user() }


/// wsl.exe writes UTF-16LE to pipes; newer builds may write UTF-8.
pub fn decode_wsl_output(bytes: &[u8]) -> String {
    let looks_utf16 = bytes.len() >= 2 && bytes.len() % 2 == 0 && bytes.iter().skip(1).step_by(2).filter(|b| **b == 0).count() * 2 >= bytes.len() / 2;
    if looks_utf16 {
        let units: Vec<u16> = bytes.chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
        String::from_utf16_lossy(&units).trim_start_matches('\u{feff}').to_string()
    } else {
        String::from_utf8_lossy(bytes).into_owned()
    }
}

/// Whether `wsl --list --quiet` output names the distro (case-insensitive, as WSL is).
pub fn distro_listed(list_output: &str, name: &str) -> bool {
    list_output
        .lines()
        .map(|line| line.trim().trim_start_matches('*').trim())
        .any(|line| line.eq_ignore_ascii_case(name))
}

#[derive(Debug, PartialEq, Eq)]
pub enum Plan {
    /// The installed image matches the bundled one.
    Use,
    /// No Nebula distro yet.
    Import,
    /// An app update bundles a different image: unregister, then import.
    Reimport,
    /// A distro with this name exists but this app did not create it; never touch it.
    Foreign,
}

pub fn plan(listed: bool, installed_version: Option<&str>, bundled_version: &str) -> Plan {
    match (listed, installed_version) {
        (false, _) => Plan::Import,
        (true, None) => Plan::Foreign,
        (true, Some(installed)) if installed.trim() == bundled_version.trim() => Plan::Use,
        (true, Some(_)) => Plan::Reimport,
    }
}

#[cfg(windows)]
mod windows {
    use super::*;
    use std::os::windows::process::CommandExt;
    use std::path::{Path, PathBuf};
    use std::process::Command;
    use tauri::Manager;

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    fn wsl(args: &[&str]) -> Result<(bool, String), String> {
        let output = Command::new("wsl.exe")
            .args(args)
            .creation_flags(CREATE_NO_WINDOW)
            .output()
            .map_err(|error| format!("{WSL_MISSING_PREFIX}WSL is not available on this computer ({error})."))?;
        let mut text = decode_wsl_output(&output.stdout);
        text.push_str(&decode_wsl_output(&output.stderr));
        Ok((output.status.success(), text))
    }

    fn image(app: &tauri::AppHandle) -> Option<(PathBuf, String)> {
        let directory = app.path().resource_dir().ok()?.join("wsl");
        let rootfs = directory.join("nebula-rootfs.tar.gz");
        let version = std::fs::read_to_string(directory.join("nebula-rootfs.version")).ok()?;
        rootfs.is_file().then(|| (rootfs, version.trim().to_string()))
    }

    fn install_directory() -> Result<PathBuf, String> {
        let base = std::env::var("LOCALAPPDATA").map_err(|_| "LOCALAPPDATA is not set".to_string())?;
        Ok(Path::new(&base).join("Nebula").join("wsl"))
    }

    /// Makes sure the Nebula distro exists and matches the bundled image.
    pub fn prepare(app: &tauri::AppHandle) -> Result<String, String> {
        let environment = super::super::wsl_environment::windows::selection(app)?;
        if let super::super::wsl_environment::Environment::Existing { distro, .. } = &environment {
            super::super::wsl_environment::windows::probe(app, &environment)?;
            let distro = distro.clone();
            super::super::wsl_environment::activate(environment);
            return Ok(distro);
        }
        let Some((rootfs, bundled)) = image(app) else {
            return Err("This build has no managed WSL image. Choose an existing distribution for development, or use the Windows installer.".into());
        };
        let (ok, list) = wsl(&["--list", "--quiet"])?;
        if !ok && !distro_listed(&list, DISTRO) {
            // A fresh Windows has wsl.exe but no WSL: listing fails with install help.
            let (status_ok, _) = wsl(&["--status"])?;
            if !status_ok {
                return Err(format!("{WSL_MISSING_PREFIX}Nebula runs its agent in WSL 2, which is not installed yet."));
            }
        }
        let directory = install_directory()?;
        let marker = directory.join("image-version");
        let installed = std::fs::read_to_string(&marker).ok();
        match plan(distro_listed(&list, DISTRO), installed.as_deref(), &bundled) {
            Plan::Use => {}
            Plan::Foreign => {
                return Err(format!(
                    "A WSL distro named {DISTRO} already exists and was not created by Nebula Desktop. Choose it as an existing distribution, or rename it before using managed WSL."
                ))
            }
            step => {
                if step == Plan::Reimport {
                    let (ok, text) = wsl(&["--unregister", DISTRO])?;
                    if !ok {
                        return Err(format!("Could not replace the old Nebula WSL distro: {}", text.trim()));
                    }
                }
                std::fs::create_dir_all(&directory).map_err(|error| format!("cannot create {}: {error}", directory.display()))?;
                let target = directory.join("disk").to_string_lossy().into_owned();
                let image = rootfs.to_string_lossy().into_owned();
                let (ok, text) = wsl(&["--import", DISTRO, target.as_str(), image.as_str(), "--version", "2"])?;
                if !ok {
                    return Err(format!("Could not set up the Nebula WSL distro: {}", text.trim()));
                }
                std::fs::write(&marker, &bundled).map_err(|error| format!("cannot record the WSL image version: {error}"))?;
            }
        }
        super::super::wsl_environment::activate(super::super::wsl_environment::Environment::Managed);
        Ok(DISTRO.to_string())
    }

    /// Installs WSL without a distro, asking for administrator rights once.
    pub fn install() -> Result<(), String> {
        let status = Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-Command",
                "Start-Process wsl.exe -Verb RunAs -Wait -ArgumentList '--install','--no-distribution'",
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .status()
            .map_err(|error| format!("cannot start the WSL installer: {error}"))?;
        if status.success() {
            Ok(())
        } else {
            Err("The WSL installer did not finish. Approve the administrator prompt, or run `wsl --install` yourself.".into())
        }
    }
}

#[cfg(windows)]
pub use windows::prepare;

#[tauri::command]
pub async fn install_wsl() -> Result<(), String> {
    #[cfg(windows)]
    {
        tauri::async_runtime::spawn_blocking(windows::install).await.map_err(|error| error.to_string())?
    }
    #[cfg(not(windows))]
    {
        Err("WSL is only used on Windows".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_utf16_and_utf8_output() {
        let utf16: Vec<u8> = "\u{feff}Ubuntu\r\nNebula\r\n".encode_utf16().flat_map(|unit| unit.to_le_bytes()).collect();
        assert_eq!(decode_wsl_output(&utf16), "Ubuntu\r\nNebula\r\n");
        assert_eq!(decode_wsl_output(b"Ubuntu\nNebula\n"), "Ubuntu\nNebula\n");
    }

    #[test]
    fn finds_the_distro_in_a_listing() {
        assert!(distro_listed("Ubuntu\r\nnebula\r\n", "Nebula"));
        assert!(distro_listed("* Nebula\n", "Nebula"));
        assert!(!distro_listed("Ubuntu\r\nNebulaOld\r\n", "Nebula"));
        assert!(!distro_listed("", "Nebula"));
    }

    #[test]
    fn plans_import_reuse_and_update() {
        assert_eq!(plan(false, None, "2026.11.27"), Plan::Import);
        assert_eq!(plan(false, Some("2026.11.27"), "2026.11.27"), Plan::Import);
        assert_eq!(plan(true, Some("2026.11.27\n"), "2026.11.27"), Plan::Use);
        assert_eq!(plan(true, Some("2026.10.01"), "2026.11.27"), Plan::Reimport);
        assert_eq!(plan(true, None, "2026.11.27"), Plan::Foreign);
    }

    #[test]
    fn uses_the_override_or_ubuntu_by_default() {
        std::env::remove_var("NEBULA_WSL_DISTRO");
        assert_eq!(active_distro(), "Ubuntu");
        std::env::set_var("NEBULA_WSL_DISTRO", "Custom");
        assert_eq!(active_distro(), "Custom");
        std::env::remove_var("NEBULA_WSL_DISTRO");
    }
}
