//! Launch immutable Linux copies, never the installer-overwritten Windows ELF.
#![cfg_attr(not(windows), allow(dead_code))]
pub const STAGE: &str = r#"
set -eu
umask 077
hash=$(sha256sum -- "$1")
hash=${hash%% *}
case "$hash" in ''|*[!0-9a-f]*) echo 'Cannot checksum the bundled runtime.' >&2; exit 1;; esac
test "${#hash}" -eq 64
directory="$HOME/.cache/nubols-desktop/runtimes/$hash"
mkdir -p -- "$directory"
target="$directory/nubols"
existing=""
if test -f "$target"; then existing=$(sha256sum -- "$target"); existing=${existing%% *}; fi
if test "$existing" != "$hash"; then
  temporary=$(mktemp "$directory/.nubols.XXXXXX")
  trap 'rm -f -- "$temporary"' EXIT HUP INT TERM
  cp -- "$1" "$temporary"
  copied=$(sha256sum -- "$temporary")
  test "${copied%% *}" = "$hash" || { echo 'Runtime copy checksum mismatch.' >&2; exit 1; }
  chmod 700 "$temporary"
  mv -f -- "$temporary" "$target"
  trap - EXIT HUP INT TERM
fi
printf '%s\n' "$target"
"#;

#[cfg(windows)]
pub fn stage(app: &tauri::AppHandle, distro: &str, user: Option<&str>) -> Result<String, String> {
    use std::os::windows::process::CommandExt;
    let source = super::runtime_binary(app)?;
    let resolved = source.canonicalize().unwrap_or(source);
    let source = super::wsl_paths::translate(&resolved.to_string_lossy(), distro)?;
    let mut command = std::process::Command::new("wsl.exe");
    command.args(["--distribution", distro]);
    if let Some(user) = user {
        command.args(["--user", user]);
    }
    let output = command
        .args(["--exec", "sh", "-c", STAGE, "nubols-runtime-stage", &source])
        .creation_flags(super::CREATE_NO_WINDOW)
        .output()
        .map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err(format!(
            "Cannot prepare the Linux runtime: {}",
            super::wsl_setup::decode_wsl_output(&output.stderr).trim()
        ));
    }
    let target = String::from_utf8(output.stdout)
        .map_err(|e| e.to_string())?
        .trim()
        .to_string();
    if !target.starts_with('/') || target.contains('\n') {
        return Err("WSL returned an invalid runtime cache path.".into());
    }
    Ok(target)
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::{fs, path::Path, process::Command};
    fn stage(home: &Path, source: &Path) -> String {
        let output = Command::new("sh")
            .args(["-c", STAGE, "fixture", source.to_str().unwrap()])
            .env("HOME", home)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        String::from_utf8(output.stdout).unwrap().trim().into()
    }
    #[test]
    fn immutable_checked_copies_survive_replacement_and_repair_corruption() {
        let home =
            std::env::temp_dir().join(format!("nubols-runtime-stage-{}", crate::random_token()));
        fs::create_dir_all(&home).unwrap();
        let source = home.join("Windows install with spaces");
        fs::write(&source, "#!/bin/sh\nprintf first").unwrap();
        let first = stage(&home, &source);
        assert_eq!(fs::read(&first).unwrap(), fs::read(&source).unwrap());
        let modified = fs::metadata(&first).unwrap().modified().unwrap();
        assert_eq!(stage(&home, &source), first);
        assert_eq!(fs::metadata(&first).unwrap().modified().unwrap(), modified);
        fs::write(&source, "#!/bin/sh\nprintf second").unwrap();
        let second = stage(&home, &source);
        assert_ne!(first, second);
        assert_eq!(Command::new(&first).output().unwrap().stdout, b"first");
        assert_eq!(Command::new(&second).output().unwrap().stdout, b"second");
        fs::write(&second, "corrupt cache").unwrap();
        assert_eq!(stage(&home, &source), second);
        assert_eq!(Command::new(&second).output().unwrap().stdout, b"second");
        fs::remove_dir_all(home).unwrap();
    }
}
