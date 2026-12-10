#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    io::{BufRead, BufReader},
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
    let Some(powershell) = std::env::var_os("SystemRoot").map(|root| {
        PathBuf::from(root).join("System32/WindowsPowerShell/v1.0/powershell.exe")
    }) else {
        navigate(&window, STARTUP_ERROR);
        return;
    };
    let child = Command::new(powershell)
        .args([
            "-NoLogo",
            "-NoProfile",
            "-STA",
            "-ExecutionPolicy",
            "RemoteSigned",
            "-File",
        ])
        .arg(runtime.join("run-local.ps1"))
        .arg("-UserData")
        .arg(data)
        .arg("-OwnerPid")
        .arg(std::process::id().to_string())
        .creation_flags(0x08000000) // CREATE_NO_WINDOW
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn();
    let Ok(mut child) = child else {
        navigate(&window, STARTUP_ERROR);
        return;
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
    let _ = child.wait();
    navigate(&window, STARTUP_ERROR);
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let runtime = app.path().resource_dir()?.join("runtime");
            let data = app.path().app_local_data_dir()?;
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
                .build()?;
            std::thread::spawn(move || supervise(window, runtime, data));
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("SAURES CRM could not start");
}
