#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod engine;

use rfd::{FileDialog, MessageButtons, MessageDialog, MessageDialogResult, MessageLevel};
use std::{
    io::{BufRead, BufReader},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, OnceLock,
    },
    thread,
    time::Duration,
};
use tauri::{
    webview::{DownloadEvent, NewWindowResponse},
    Url, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};

fn message(text: &str) {
    MessageDialog::new()
        .set_title("MotionCapture")
        .set_level(MessageLevel::Error)
        .set_description(text)
        .show();
}

fn session_url(value: &str) -> Option<Url> {
    let url = Url::parse(value).ok()?;
    let token = url.fragment()?;
    (url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port().is_some_and(|port| port > 1023)
        && url.path() == "/"
        && url.username().is_empty()
        && url.password().is_none()
        && url.query().is_none()
        && token.len() == 43
        && token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'))
    .then_some(url)
}

fn confirm(kind: &str) -> bool {
    let prompt = match kind {
        "recording" => "正在录制。退出会释放设备，并将当前片段保留为未完成状态。确定退出？",
        "verify" => "正在校验原片。确定等待校验完成后退出？",
        _ => "有任务正在运行。确定取消当前任务并退出？已完成的数据会保留。",
    };
    MessageDialog::new()
        .set_title("关闭 MotionCapture")
        .set_level(MessageLevel::Warning)
        .set_description(prompt)
        .set_buttons(MessageButtons::YesNo)
        .show()
        == MessageDialogResult::Yes
}

fn start(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let simulate = std::env::args_os().any(|s| s == "--simulate");
    let authorized = Arc::new(OnceLock::<String>::new());
    let nav = authorized.clone();
    let downloads = authorized.clone();
    let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("MotionCapture · 正在启动")
        .inner_size(1366.0, 830.0)
        .min_inner_size(1024.0, 640.0)
        .center()
        .disable_drag_drop_handler()
        .on_navigation(move |url| {
            if let Some(origin) = nav.get() {
                url.origin().ascii_serialization() == *origin && url.path() == "/"
            } else {
                matches!(url.host_str(), Some("tauri.localhost") | Some("localhost"))
                    || url.as_str() == "about:blank"
            }
        })
        .on_new_window(|_, _| NewWindowResponse::Deny)
        .on_download(move |_, event| {
            if let DownloadEvent::Requested { url, destination } = event {
                let Some(origin) = downloads.get() else {
                    return false;
                };
                if url.scheme() != "blob" || url.origin().ascii_serialization() != *origin {
                    return false;
                }
                let name = destination
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or("MotionCapture");
                if let Some(file) = FileDialog::new()
                    .set_title("保存导出文件")
                    .set_file_name(name)
                    .save_file()
                {
                    *destination = file;
                } else {
                    return false;
                }
            }
            true
        })
        .build()?;

    let mut backend = engine::start(simulate)?;
    let requesting = Arc::new(AtomicBool::new(false));
    let pending = requesting.clone();
    let control = backend.control.clone();
    let app_handle = app.handle().clone();
    window.on_window_event(move |event| {
        if let WindowEvent::CloseRequested { api, .. } = event {
            api.prevent_close();
            if !pending.swap(true, Ordering::AcqRel) && control.send("close").is_err() {
                app_handle.exit(1);
            }
        }
    });
    let app_handle = app.handle().clone();
    let watchdog = app.handle().clone();
    let ready = authorized.clone();
    thread::spawn(move || {
        thread::park_timeout(Duration::from_secs(60));
        if ready.get().is_none() {
            message("本地服务启动超时。请检查安装目录和安全软件，重启后再试。");
            watchdog.exit(1);
        }
    });
    thread::spawn(move || {
        let mut failed = false;
        for line in BufReader::new(backend.events).lines().map_while(Result::ok) {
            let Ok(item) = serde_json::from_str::<serde_json::Value>(&line) else {
                continue;
            };
            match item["event"].as_str() {
                Some("ready") => {
                    let Some(url) = item["url"].as_str().and_then(session_url) else {
                        failed = true;
                        break;
                    };
                    if authorized.set(url.origin().ascii_serialization()).is_err() {
                        failed = true;
                        break;
                    }
                    let edition = if item["cuda"] == true {
                        "NVIDIA"
                    } else {
                        "CPU"
                    };
                    let mode = if simulate { "模拟" } else { "本机" };
                    let title = format!(
                        "MotionCapture {} · {edition} · {mode}",
                        env!("CARGO_PKG_VERSION")
                    );
                    let _ = window.set_title(&title);
                    if window.navigate(url).is_err() {
                        failed = true;
                        break;
                    }
                }
                Some("confirm") => {
                    if confirm(item["kind"].as_str().unwrap_or("busy")) {
                        if backend.control.send("shutdown").is_err() {
                            break;
                        }
                    } else {
                        requesting.store(false, Ordering::Release);
                    }
                }
                Some("closing") => {
                    let _ = window.set_title("MotionCapture · 正在释放设备并保存数据");
                    let _ = window.set_enabled(false);
                }
                _ => {}
            }
        }
        if failed {
            let _ = backend.child.kill();
        }
        let status = backend.child.wait();
        if failed || !status.is_ok_and(|s| s.success()) {
            message("本地服务意外停止。请从开始菜单重新启动，或检查应用日志。");
            app_handle.exit(1);
        } else {
            app_handle.exit(0);
        }
        // Keep the job alive until Python has released its children.
        drop(backend._job);
    });
    Ok(())
}

fn main() {
    if tauri::Builder::default()
        .setup(start)
        .run(tauri::generate_context!())
        .is_err()
    {
        message("无法启动工作区。请确认 WebView2 可用，并使用安装程序修复应用。");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_local_session_fragments_can_boot_the_window() {
        let token = "a".repeat(43);
        assert!(session_url(&format!("http://127.0.0.1:53200/#{token}")).is_some());
        for origin in [
            "https://127.0.0.1:53200",
            "http://127.0.0.1:80",
            "http://localhost:53200",
            "http://127.0.0.1:53200/other",
            "http://user@127.0.0.1:53200",
        ] {
            assert!(session_url(&format!("{origin}/#{token}")).is_none());
        }
        assert!(session_url("http://127.0.0.1:53200/#short").is_none());
    }
}
