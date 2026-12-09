#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
// Local pilot shell only. No IPC commands, plugins, remote privileges, or DB credentials.
fn main() {
    tauri::Builder::default()
        .setup(|app| {
            tauri::WebviewWindowBuilder::new(
                app,
                "main",
                tauri::WebviewUrl::External("http://127.0.0.1:8790/".parse()?),
            )
            .title("SAURES CRM — Pilot")
            .inner_size(1440.0, 900.0)
            .min_inner_size(800.0, 600.0)
            .on_navigation(|url| {
                url.scheme() == "http"
                    && url.host_str() == Some("127.0.0.1")
                    && url.port() == Some(8790)
                    && url.username().is_empty()
                    && url.password().is_none()
            })
            .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
            .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("SAURES CRM pilot shell could not start");
}
