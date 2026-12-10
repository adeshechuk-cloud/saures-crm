#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    fs::{self, File},
    io::{BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    path::PathBuf,
    process::{Command, Stdio},
};
use tauri::{Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const API: &str = "http://127.0.0.1:8790/";
const STARTUP_ERROR: &str = "http://tauri.localhost/error.html";

fn navigate(window: &WebviewWindow, target: &str) {
    if let Ok(url) = target.parse() {
        let _ = window.navigate(url);
    }
}

fn supervise(window: WebviewWindow, runtime: PathBuf, data: PathBuf) {
    let Ok(mut log) = File::create(data.join("launcher.log")) else {
        navigate(&window, STARTUP_ERROR);
        return;
    };
    let script = runtime.join("run-local.ps1");
    if !script.is_file() {
        let _ = writeln!(log, "Packaged startup script missing: {}", script.display());
        navigate(&window, STARTUP_ERROR);
        return;
    }
    let Some(powershell_dir) = std::env::var_os("SystemRoot").map(|root| {
        PathBuf::from(root).join("System32/WindowsPowerShell/v1.0")
    }) else {
        let _ = writeln!(log, "Windows SystemRoot is missing.");
        navigate(&window, STARTUP_ERROR);
        return;
    };
    let Ok(stderr) = log.try_clone() else {
        navigate(&window, STARTUP_ERROR);
        return;
    };
    let child = Command::new(powershell_dir.join("powershell.exe"))
        // A terminal running PowerShell 7 may supply incompatible modules to Windows PowerShell.
        .env("PSModulePath", powershell_dir.join("Modules"))
        .args([
            "-NoLogo",
            "-NoProfile",
            "-STA",
            "-ExecutionPolicy",
            "RemoteSigned",
            "-File",
        ])
        // Windows PowerShell can classify the extended local-drive prefix as a network path.
        // Pass a conventional local path while keeping RemoteSigned in effect.
        .arg(dunce::simplified(&script))
        .arg("-UserData")
        .arg(dunce::simplified(&data))
        .arg("-OwnerPid")
        .arg(std::process::id().to_string())
        .creation_flags(0x08000000) // CREATE_NO_WINDOW
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(stderr))
        .spawn();
    let mut child = match child {
        Ok(child) => child,
        Err(error) => {
            let _ = writeln!(log, "Could not start Windows PowerShell: {error}");
            navigate(&window, STARTUP_ERROR);
            return;
        }
    };

    if let Some(output) = child.stdout.take() {
        for line in BufReader::new(output).lines().map_while(Result::ok) {
            match line.trim() {
                "READY" => navigate(&window, API),
                "ERROR" => navigate(&window, STARTUP_ERROR),
                _ => {}
            }
        }
    }
    if let Ok(status) = child.wait() {
        let _ = writeln!(log, "Windows PowerShell exited: {status}");
    }
    navigate(&window, STARTUP_ERROR);
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let runtime = app.path().resource_dir()?.join("runtime");
            let data = app.path().app_local_data_dir()?;
            fs::create_dir_all(&data)?;
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("SAURES CRM")
                .inner_size(1440.0, 900.0)
                .min_inner_size(800.0, 600.0)
                .on_navigation(|url| {
                    let allowed_origin = match url.host_str() {
                        Some("127.0.0.1") => url.scheme() == "http" && url.port() == Some(8790),
                        Some("tauri.localhost") => {
                            url.scheme() == "http"
                                && url.port().is_none()
                                && matches!(url.path(), "/" | "/index.html" | "/error.html")
                        }
                        _ => false,
                    };
                    allowed_origin && url.username().is_empty() && url.password().is_none()
                })
                .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                .build()
                .map_err(|error| {
                    let _ = fs::write(data.join("launcher.log"), format!("WebView initialization failed: {error}"));
                    error
                })?;
            std::thread::spawn(move || supervise(window, runtime, data));
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("SAURES CRM could not start");
}
