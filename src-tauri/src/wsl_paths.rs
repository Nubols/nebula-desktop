//! Translate Windows picker paths without losing which WSL distro owns a UNC path.
pub fn translate(raw: &str, distro: &str) -> Result<String, String> {
    let normalized = raw.replace('\\', "/");
    let lower = normalized.to_ascii_lowercase();
    let normalized = if lower.starts_with("//?/unc/") {
        format!("//{}", &normalized[8..])
    } else if lower.starts_with("//?/") {
        normalized[4..].to_string()
    } else if lower.starts_with("unc/") {
        format!("//{}", &normalized[4..])
    } else { normalized };
    let lower = normalized.to_ascii_lowercase();
    for prefix in ["//wsl.localhost/", "//wsl$/"] {
        if lower.starts_with(prefix) {
            let rest = &normalized[prefix.len()..];
            let (owner, path) = rest.split_once('/').unwrap_or((rest, ""));
            if !owner.eq_ignore_ascii_case(distro) {
                return Err(format!("This folder belongs to WSL distribution '{owner}', but Nubols is using '{distro}'. Select '{owner}' in Settings → Linux environment first."));
            }
            return Ok(format!("/{}", path.trim_start_matches('/')));
        }
    }
    let bytes = normalized.as_bytes();
    if bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' && bytes[2] == b'/' {
        return Ok(format!("/mnt/{}/{}", (bytes[0] as char).to_ascii_lowercase(), &normalized[3..]));
    }
    Err(format!("cannot expose Windows path to WSL: {raw}"))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn translates_picker_unc_forms() {
        for path in [r"\\wsl.localhost\Ubuntu\home\jorge\nubols-agent", r"\\?\UNC\wsl.localhost\Ubuntu\home\jorge\nubols-agent",
                     r"UNC/wsl.localhost/Ubuntu/home/jorge/nubols-agent", r"\\wsl$\Ubuntu\home\jorge\nubols-agent"] {
            assert_eq!(translate(path, "Ubuntu").unwrap(), "/home/jorge/nubols-agent");
        }
        assert_eq!(translate(r"\\?\UNC\WSL.LOCALHOST\ubuntu\home\a folder", "Ubuntu").unwrap(), "/home/a folder");
    }
    #[test] fn drive_paths_and_distro_roots() {
        assert_eq!(translate(r"\\?\C:\Users\Jorge\My Project", "Ubuntu").unwrap(), "/mnt/c/Users/Jorge/My Project");
        assert_eq!(translate(r"\\wsl.localhost\Ubuntu\", "Ubuntu").unwrap(), "/");
        assert!(translate(r"\\server\share\project", "Ubuntu").is_err());
    }
    #[test] fn rejects_other_distros_instead_of_using_the_wrong_linux_files() {
        let error = translate(r"\\wsl.localhost\Ubuntu\home\jorge", "Nubols").unwrap_err();
        assert!(error.contains("Ubuntu") && error.contains("Nubols"));
    }
}
