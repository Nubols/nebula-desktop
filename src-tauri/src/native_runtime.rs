use crate::runtime_endpoint::{api_ready, choose_port};
use std::{
    fs::OpenOptions,
    os::unix::{fs::OpenOptionsExt, process::CommandExt},
    path::Path,
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

pub struct NativeRuntime {
    pub port: u16,
    child: Child,
    stopped: bool,
}

impl NativeRuntime {
    pub fn start(binary: &Path, workspace: &Path, token: &str) -> Result<Self, String> {
        let port = choose_port(7777)?;
        let state = workspace.join(".nubols");
        std::fs::create_dir_all(&state)
            .map_err(|error| format!("cannot create runtime state: {error}"))?;
        let log_path = state.join("desktop-runtime.log");
        let log = OpenOptions::new()
            .create(true)
            .append(true)
            .mode(0o600)
            .open(&log_path)
            .map_err(|error| format!("cannot open runtime log: {error}"))?;
        let stderr = log
            .try_clone()
            .map_err(|error| format!("cannot open runtime log: {error}"))?;
        let child = Command::new(binary)
            .args(["--serve", "--workspace"]).arg(workspace)
            .arg("--nubols-dir").arg(&state)
            .current_dir(workspace)
            .env("NUBOLS_HTTP_PORT", port.to_string())
            .env("NUBOLS_HTTP_BIND", "127.0.0.1")
            .env("NUBOLS_HTTP_TOKEN", token)
            .env("NUBOLS_HTTP_ALLOWED_ORIGINS", "tauri://localhost,http://tauri.localhost,https://tauri.localhost,http://127.0.0.1:5173")
            .stdin(Stdio::null()).stdout(log).stderr(stderr)
            .process_group(0).spawn()
            .map_err(|error| format!("cannot start bundled runtime: {error}"))?;
        let mut runtime = Self {
            port,
            child,
            stopped: false,
        };
        let deadline = Instant::now() + Duration::from_secs(10);
        while Instant::now() < deadline {
            if let Some(status) = runtime
                .child
                .try_wait()
                .map_err(|error| error.to_string())?
            {
                return Err(format!(
                    "Nubols exited before its API was ready ({status}); see {}",
                    log_path.display()
                ));
            }
            if api_ready(runtime.port, token) {
                return Ok(runtime);
            }
            thread::sleep(Duration::from_millis(100));
        }
        Err(format!(
            "Nubols did not become ready within 10 seconds; see {}",
            log_path.display()
        ))
    }

    pub fn stop(&mut self) {
        if self.stopped {
            return;
        }
        self.stopped = true;
        // Kill only the process group created by this launcher, including its tools.
        let group = -(self.child.id() as i32);
        unsafe {
            libc::kill(group, libc::SIGTERM);
        }
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                break;
            }
            thread::sleep(Duration::from_millis(25));
        }
        unsafe {
            libc::kill(group, libc::SIGKILL);
        }
        let _ = self.child.wait();
    }
}

impl Drop for NativeRuntime {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[ignore = "requires a bundled runtime"]
    fn bundled_runtime_starts_authenticates_and_stops() {
        let binary = std::env::var("NUBOLS_DESKTOP_TEST_RUNTIME")
            .expect("set NUBOLS_DESKTOP_TEST_RUNTIME to the bundled agent path");
        let workspace =
            std::env::temp_dir().join(format!("nubols-desktop-smoke-{}", std::process::id()));
        std::fs::create_dir_all(&workspace).unwrap();
        let token = "desktop-smoke-token-not-a-credential";
        let mut runtime = NativeRuntime::start(Path::new(&binary), &workspace, token).unwrap();
        assert!(api_ready(runtime.port, token));
        assert!(!api_ready(runtime.port, "wrong-token"));
        let second_workspace = workspace.join("second");
        std::fs::create_dir_all(&second_workspace).unwrap();
        let mut second =
            NativeRuntime::start(Path::new(&binary), &second_workspace, "second-token").unwrap();
        assert_ne!(runtime.port, second.port);
        assert!(api_ready(runtime.port, token));
        assert!(api_ready(second.port, "second-token"));
        second.stop();
        runtime.stop();
        assert!(!api_ready(runtime.port, token));
        std::fs::remove_dir_all(workspace).unwrap();
    }
}
