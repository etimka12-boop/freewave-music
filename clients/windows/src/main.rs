#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod api;
mod audio;
mod connect;
mod covers;
mod eq;
mod models;
mod smtc;
mod storage;
mod tray;
mod ui;

use crate::api::ApiClient;
use crate::storage::LocalStorage;
use crate::ui::FreeWaveApp;

fn load_app_icon() -> Option<egui::IconData> {
    let bytes = include_bytes!("../icons/128x128.png");
    let img = image::load_from_memory(bytes).ok()?.to_rgba8();
    let (w, h) = img.dimensions();
    Some(egui::IconData {
        rgba: img.into_raw(),
        width: w,
        height: h,
    })
}

#[cfg(windows)]
fn focus_existing_or_lock() -> bool {
    use std::ptr::null;
    use windows_sys::Win32::Foundation::{ERROR_ALREADY_EXISTS, GetLastError};
    use windows_sys::Win32::System::Threading::CreateMutexW;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        FindWindowW, SetForegroundWindow, ShowWindow, SW_RESTORE, SW_SHOW,
    };

    let name: Vec<u16> = "Local\\FreeWaveNativeSingleInstance\0".encode_utf16().collect();
    unsafe {
        let m = CreateMutexW(null(), 0, name.as_ptr());
        if !m.is_null() && GetLastError() == ERROR_ALREADY_EXISTS {
            let title: Vec<u16> = "FreeWave\0".encode_utf16().collect();
            let hw = FindWindowW(null(), title.as_ptr());
            if !hw.is_null() {
                ShowWindow(hw, SW_SHOW);
                ShowWindow(hw, SW_RESTORE);
                SetForegroundWindow(hw);
            }
            return false;
        }
    }
    true
}

#[cfg(not(windows))]
fn focus_existing_or_lock() -> bool {
    true
}

fn install_panic_hook() {
    let prev = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let thread = std::thread::current()
            .name()
            .unwrap_or("unnamed")
            .to_string();
        let loc = info
            .location()
            .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
            .unwrap_or_else(|| "unknown".to_string());
        let msg = if let Some(s) = info.payload().downcast_ref::<&str>() {
            (*s).to_string()
        } else if let Some(s) = info.payload().downcast_ref::<String>() {
            s.clone()
        } else {
            "non-string panic".to_string()
        };
        crate::storage::append_diag_log(&format!("PANIC thread={thread} at {loc}: {msg}"));
        prev(info);
    }));
}

fn main() -> eframe::Result<()> {
    if !focus_existing_or_lock() {
        return Ok(());
    }
    install_panic_hook();

    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .expect("tokio runtime");

    let storage = LocalStorage::init();
    let saved_settings = storage.load_settings();
    let init_w = saved_settings.window_width.unwrap_or(1220.0).clamp(620.0, 3400.0);
    let init_h = saved_settings.window_height.unwrap_or(780.0).clamp(440.0, 2100.0);
    let api = ApiClient::new(storage);

    let mut viewport = egui::ViewportBuilder::default()
        .with_title("FreeWave")
        .with_inner_size([init_w, init_h])
        .with_min_inner_size([620.0, 440.0]);
    if let (Some(x), Some(y)) = (saved_settings.window_x, saved_settings.window_y) {
        if tray::is_valid_saved_pos(x, y) {
            viewport = viewport.with_position([x, y]);
        }
    }
    if let Some(icon) = load_app_icon() {
        viewport = viewport.with_icon(std::sync::Arc::new(icon));
    }

    let native_options = eframe::NativeOptions {
        viewport,
        ..Default::default()
    };

    eframe::run_native(
        "FreeWave",
        native_options,
        Box::new(move |cc| Ok(Box::new(FreeWaveApp::new(cc, rt, api)))),
    )
}
