use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrayAction {
    Show,
    TogglePlayPause,
    NextTrack,
    PrevTrack,
    Quit,
    MediaFallbackNext,
    MediaFallbackPrev,
    MediaFallbackPlayPause,
    MediaFallbackStop,
}

static QUIT_REQUESTED: AtomicBool = AtomicBool::new(false);
static LAST_RESTORE_MS: AtomicU64 = AtomicU64::new(0);
static LAST_SMTC_HANDLED_MS: AtomicU64 = AtomicU64::new(0);
static LAST_AUDIO_PLAYING_MS: AtomicU64 = AtomicU64::new(0);
static LAST_MEDIA_PAUSE_MS: AtomicU64 = AtomicU64::new(0);

pub fn is_quit_requested() -> bool {
    QUIT_REQUESTED.load(Ordering::Relaxed)
}

pub fn request_quit() {
    QUIT_REQUESTED.store(true, Ordering::Relaxed);
}

fn now_ms() -> u64 {
    use std::time::{SystemTime, UNIX_EPOCH};
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

pub fn note_smtc_handled() {
    LAST_SMTC_HANDLED_MS.store(now_ms(), Ordering::Relaxed);
}

pub fn note_audio_playing() {
    LAST_AUDIO_PLAYING_MS.store(now_ms(), Ordering::Relaxed);
}

pub fn note_media_paused() {
    LAST_MEDIA_PAUSE_MS.store(now_ms(), Ordering::Relaxed);
}

fn smtc_handled_since(since_ms: u64, last_smtc_ms: u64) -> bool {
    last_smtc_ms != 0 && last_smtc_ms >= since_ms
}

fn should_resume_on_media_fallback(now: u64, last_playing: u64, last_media_pause: u64) -> bool {
    let recently_paused = last_media_pause != 0 && now.saturating_sub(last_media_pause) <= 15 * 60 * 1000;
    let recently_played = last_playing != 0 && now.saturating_sub(last_playing) <= 10 * 60 * 1000;
    recently_paused || recently_played
}

pub fn should_resume_from_media_key() -> bool {
    should_resume_on_media_fallback(
        now_ms(),
        LAST_AUDIO_PLAYING_MS.load(Ordering::Relaxed),
        LAST_MEDIA_PAUSE_MS.load(Ordering::Relaxed),
    )
}

pub fn recently_restored() -> bool {
    let prev = LAST_RESTORE_MS.load(Ordering::Relaxed);
    prev != 0 && now_ms().saturating_sub(prev) < 400
}

#[cfg(windows)]
pub fn hide_window(hwnd: Option<*mut std::ffi::c_void>) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{ShowWindow, SW_HIDE};
    if let Some(hw) = hwnd {
        if !hw.is_null() {
            unsafe {
                ShowWindow(hw, SW_HIDE);
            }
        }
    }
}

#[cfg(not(windows))]
pub fn hide_window(_hwnd: Option<*mut std::ffi::c_void>) {}

#[cfg(windows)]
pub fn restore_window(hwnd: Option<*mut std::ffi::c_void>) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        SetForegroundWindow, ShowWindow, SW_RESTORE, SW_SHOW,
    };
    LAST_RESTORE_MS.store(now_ms(), Ordering::Relaxed);
    if let Some(hw) = hwnd {
        if !hw.is_null() {
            unsafe {
                ShowWindow(hw, SW_SHOW);
                ShowWindow(hw, SW_RESTORE);
                SetForegroundWindow(hw);
            }
        }
    }
}

#[cfg(not(windows))]
pub fn restore_window(_hwnd: Option<*mut std::ffi::c_void>) {}

#[cfg(windows)]
pub fn is_window_visible(hwnd: Option<*mut std::ffi::c_void>) -> bool {
    use windows_sys::Win32::UI::WindowsAndMessaging::IsWindowVisible;
    match hwnd {
        Some(hw) if !hw.is_null() => unsafe { IsWindowVisible(hw) != 0 },
        _ => true,
    }
}

#[cfg(not(windows))]
pub fn is_window_visible(_hwnd: Option<*mut std::ffi::c_void>) -> bool {
    true
}

/// Validates that a saved logical window position is reasonable (not Windows' -32000 minimized sentinel).
pub fn is_valid_saved_pos(x: f32, y: f32) -> bool {
    x.is_finite() && y.is_finite() && (-4000.0..=10000.0).contains(&x) && (-2000.0..=6000.0).contains(&y)
}

#[cfg(windows)]
mod imp {
    use super::{
        now_ms, request_quit, smtc_handled_since, TrayAction, LAST_RESTORE_MS, LAST_SMTC_HANDLED_MS,
    };
    use std::cell::RefCell;
    use std::ffi::c_void;
    use std::mem::{size_of, zeroed};
    use std::ptr::{null, null_mut};
    use std::sync::atomic::{AtomicIsize, Ordering};
    use std::sync::Arc;
    use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, WPARAM};
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::UI::Shell::{
        Shell_NotifyIconW, NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NOTIFYICONDATAW,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        AppendMenuW, CallNextHookEx, CreatePopupMenu, CreateWindowExW, DefWindowProcW, DestroyMenu,
        DestroyWindow, DispatchMessageW, GetCursorPos, GetMessageW, KillTimer, LoadIconW,
        LoadImageW, PostMessageW, PostQuitMessage, RegisterClassW, RegisterWindowMessageW,
        SetForegroundWindow, SetTimer, SetWindowsHookExW, ShowWindow, TrackPopupMenu,
        TranslateMessage, UnhookWindowsHookEx, HHOOK, IDI_APPLICATION, IMAGE_ICON, KBDLLHOOKSTRUCT,
        LR_DEFAULTCOLOR, LR_SHARED, MF_SEPARATOR, MF_STRING, MSG, SW_RESTORE, SW_SHOW,
        TPM_BOTTOMALIGN, TPM_RETURNCMD, TPM_RIGHTBUTTON, WH_KEYBOARD_LL, WM_APP, WM_CLOSE,
        WM_CONTEXTMENU, WM_KEYDOWN, WM_LBUTTONDBLCLK, WM_LBUTTONUP, WM_NULL, WM_RBUTTONUP,
        WM_SYSKEYDOWN, WM_TIMER, WNDCLASSW,
    };

    const TRAY_MSG: u32 = WM_APP + 1;
    const MEDIA_KEY_MSG: u32 = WM_APP + 2;
    const TRAY_UID: u32 = 1;
    const MEDIA_FALLBACK_TIMER_ID: usize = 701;
    const MEDIA_FALLBACK_DELAY_MS: u32 = 85;

    const VK_MEDIA_NEXT_TRACK: u32 = 0xB0;
    const VK_MEDIA_PREV_TRACK: u32 = 0xB1;
    const VK_MEDIA_STOP: u32 = 0xB2;
    const VK_MEDIA_PLAY_PAUSE: u32 = 0xB3;

    static MEDIA_HOOK_TARGET_HWND: AtomicIsize = AtomicIsize::new(0);

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(Some(0)).collect()
    }

    struct TrayCtx {
        main_hwnd: isize,
        taskbar_msg: u32,
        hicon: isize,
        hook: HHOOK,
        icon_removed: bool,
        last_media_vk: u32,
        last_media_ms: u64,
        pending_media: Option<(u32, u64)>,
        cb: Box<dyn Fn(TrayAction) + Send + Sync>,
    }

    unsafe fn cleanup_tray_resources(hwnd: HWND) {
        MEDIA_HOOK_TARGET_HWND.store(0, Ordering::Relaxed);
        KillTimer(hwnd, MEDIA_FALLBACK_TIMER_ID);
        let (hook, should_del_icon) = TRAY_CTX.with(|c| {
            c.borrow_mut().as_mut().map_or((null_mut(), false), |st| {
                let h = st.hook;
                st.hook = null_mut();
                let del = !st.icon_removed;
                st.icon_removed = true;
                (h, del)
            })
        });
        if !hook.is_null() {
            UnhookWindowsHookEx(hook);
        }
        if should_del_icon {
            del_icon(hwnd);
        }
    }

    thread_local! {
        static TRAY_CTX: RefCell<Option<TrayCtx>> = const { RefCell::new(None) };
    }

    unsafe extern "system" fn media_key_hook(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        if code >= 0 && (wp as u32 == WM_KEYDOWN || wp as u32 == WM_SYSKEYDOWN) && lp != 0 {
            let kb = &*(lp as *const KBDLLHOOKSTRUCT);
            let vk = kb.vkCode;
            if matches!(
                vk,
                VK_MEDIA_NEXT_TRACK | VK_MEDIA_PREV_TRACK | VK_MEDIA_STOP | VK_MEDIA_PLAY_PAUSE
            ) {
                let hw = MEDIA_HOOK_TARGET_HWND.load(Ordering::Relaxed);
                if hw != 0 {
                    PostMessageW(hw as HWND, MEDIA_KEY_MSG, vk as WPARAM, 0);
                }
            }
        }
        CallNextHookEx(null_mut(), code, wp, lp)
    }

    unsafe fn add_icon(hwnd: HWND, hicon: *mut c_void) {
        let mut nid: NOTIFYICONDATAW = zeroed();
        nid.cbSize = size_of::<NOTIFYICONDATAW>() as u32;
        nid.hWnd = hwnd;
        nid.uID = TRAY_UID;
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
        nid.uCallbackMessage = TRAY_MSG;
        nid.hIcon = hicon;
        let tip: Vec<u16> = "FreeWave".encode_utf16().collect();
        let n = tip.len().min(nid.szTip.len() - 1);
        nid.szTip[..n].copy_from_slice(&tip[..n]);
        Shell_NotifyIconW(NIM_ADD, &nid);
    }

    unsafe fn del_icon(hwnd: HWND) {
        let mut nid: NOTIFYICONDATAW = zeroed();
        nid.cbSize = size_of::<NOTIFYICONDATAW>() as u32;
        nid.hWnd = hwnd;
        nid.uID = TRAY_UID;
        Shell_NotifyIconW(NIM_DELETE, &nid);
    }

    unsafe fn restore_hwnd(main_hwnd: isize) {
        LAST_RESTORE_MS.store(now_ms(), Ordering::Relaxed);
        if main_hwnd != 0 {
            let hw = main_hwnd as HWND;
            ShowWindow(hw, SW_SHOW);
            ShowWindow(hw, SW_RESTORE);
            SetForegroundWindow(hw);
        }
    }

    unsafe extern "system" fn tray_wndproc(
        hwnd: HWND,
        msg: u32,
        wp: WPARAM,
        lp: LPARAM,
    ) -> LRESULT {
        let tb_msg = TRAY_CTX.with(|c| c.borrow().as_ref().map_or(0, |s| s.taskbar_msg));
        if tb_msg != 0 && msg == tb_msg {
            let hicon = TRAY_CTX.with(|c| c.borrow().as_ref().map_or(0, |s| s.hicon));
            add_icon(hwnd, hicon as *mut c_void);
            return 0;
        }
        match msg {
            MEDIA_KEY_MSG => {
                let vk = wp as u32;
                let now = now_ms();
                let should_arm = TRAY_CTX.with(|c| {
                    let mut b = c.borrow_mut();
                    let Some(ref mut st) = *b else { return false };
                    // Debounce rapid key bounce / auto-repeat (< 120 ms)
                    if st.last_media_vk == vk && now.saturating_sub(st.last_media_ms) < 120 {
                        return false;
                    }
                    st.last_media_vk = vk;
                    st.last_media_ms = now;
                    st.pending_media = Some((vk, now));
                    true
                });
                if should_arm {
                    SetTimer(hwnd, MEDIA_FALLBACK_TIMER_ID, MEDIA_FALLBACK_DELAY_MS, None);
                }
                0
            }
            WM_TIMER if wp == MEDIA_FALLBACK_TIMER_ID => {
                KillTimer(hwnd, MEDIA_FALLBACK_TIMER_ID);
                let pending = TRAY_CTX.with(|c| {
                    c.borrow_mut()
                        .as_mut()
                        .and_then(|st| st.pending_media.take())
                });
                if let Some((vk, pressed_at)) = pending {
                    let last_smtc = LAST_SMTC_HANDLED_MS.load(Ordering::Relaxed);
                    // Only trigger fallback when native Windows SMTC did not deliver the key (e.g. SW_HIDE tray window)
                    if !smtc_handled_since(pressed_at.saturating_sub(40), last_smtc) {
                        let act = match vk {
                            VK_MEDIA_NEXT_TRACK => Some(TrayAction::MediaFallbackNext),
                            VK_MEDIA_PREV_TRACK => Some(TrayAction::MediaFallbackPrev),
                            VK_MEDIA_PLAY_PAUSE => Some(TrayAction::MediaFallbackPlayPause),
                            VK_MEDIA_STOP => Some(TrayAction::MediaFallbackStop),
                            _ => None,
                        };
                        if let Some(a) = act {
                            TRAY_CTX.with(|c| {
                                if let Some(ref st) = *c.borrow() {
                                    (st.cb)(a);
                                }
                            });
                        }
                    }
                }
                0
            }
            TRAY_MSG => {
                let ev = (lp & 0xFFFF) as u32;
                if ev == WM_LBUTTONUP || ev == WM_LBUTTONDBLCLK {
                    let main_hw = TRAY_CTX.with(|c| c.borrow().as_ref().map_or(0, |s| s.main_hwnd));
                    restore_hwnd(main_hw);
                    TRAY_CTX.with(|c| {
                        if let Some(ref st) = *c.borrow() {
                            (st.cb)(TrayAction::Show);
                        }
                    });
                } else if ev == WM_RBUTTONUP || ev == WM_CONTEXTMENU {
                    let mut pt: POINT = zeroed();
                    GetCursorPos(&mut pt);
                    SetForegroundWindow(hwnd);
                    let menu = CreatePopupMenu();
                    if !menu.is_null() {
                        AppendMenuW(menu, MF_STRING, 1, wide("Открыть FreeWave").as_ptr());
                        AppendMenuW(menu, MF_STRING, 2, wide("Пауза / Воспроизвести").as_ptr());
                        AppendMenuW(menu, MF_STRING, 5, wide("Предыдущий трек").as_ptr());
                        AppendMenuW(menu, MF_STRING, 3, wide("Следующий трек").as_ptr());
                        AppendMenuW(menu, MF_SEPARATOR, 0, null());
                        AppendMenuW(menu, MF_STRING, 4, wide("Выход").as_ptr());
                        let cmd = TrackPopupMenu(
                            menu,
                            TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_BOTTOMALIGN,
                            pt.x,
                            pt.y,
                            0,
                            hwnd,
                            null(),
                        );
                        DestroyMenu(menu);
                        PostMessageW(hwnd, WM_NULL, 0, 0);
                        match cmd {
                            1 => {
                                let main_hw = TRAY_CTX.with(|c| c.borrow().as_ref().map_or(0, |s| s.main_hwnd));
                                restore_hwnd(main_hw);
                                TRAY_CTX.with(|c| {
                                    if let Some(ref st) = *c.borrow() {
                                        (st.cb)(TrayAction::Show);
                                    }
                                });
                            }
                            2 => {
                                TRAY_CTX.with(|c| {
                                    if let Some(ref st) = *c.borrow() {
                                        (st.cb)(TrayAction::TogglePlayPause);
                                    }
                                });
                            }
                            3 => {
                                TRAY_CTX.with(|c| {
                                    if let Some(ref st) = *c.borrow() {
                                        (st.cb)(TrayAction::NextTrack);
                                    }
                                });
                            }
                            5 => {
                                TRAY_CTX.with(|c| {
                                    if let Some(ref st) = *c.borrow() {
                                        (st.cb)(TrayAction::PrevTrack);
                                    }
                                });
                            }
                            4 => {
                                request_quit();
                                let main_hw = TRAY_CTX.with(|c| c.borrow().as_ref().map_or(0, |s| s.main_hwnd));
                                // Stop audio immediately inside callback without waiting for hidden eframe::App::update
                                TRAY_CTX.with(|c| {
                                    if let Some(ref st) = *c.borrow() {
                                        (st.cb)(TrayAction::Quit);
                                    }
                                });
                                // Synchronously remove tray icon and keyboard hook right now so no ghost icon remains
                                cleanup_tray_resources(hwnd);
                                DestroyWindow(hwnd);
                                PostQuitMessage(0);
                                if main_hw != 0 {
                                    PostMessageW(main_hw as HWND, WM_CLOSE, 0, 0);
                                }
                                // When main window is SW_HIDE, winit/eframe may ignore WM_CLOSE until shown;
                                // guarantee clean process exit right after audio/icon/hook teardown.
                                let _ = std::thread::Builder::new()
                                    .name("hm-quit-watchdog".into())
                                    .spawn(|| {
                                        std::thread::sleep(std::time::Duration::from_millis(180));
                                        std::process::exit(0);
                                    });
                            }
                            _ => {}
                        }
                    }
                }
                0
            }
            WM_CLOSE => {
                cleanup_tray_resources(hwnd);
                DestroyWindow(hwnd);
                PostQuitMessage(0);
                0
            }
            _ => DefWindowProcW(hwnd, msg, wp, lp),
        }
    }

    pub struct TrayController {
        tray_hwnd: Arc<AtomicIsize>,
        exited: Arc<std::sync::atomic::AtomicBool>,
    }

    impl TrayController {
        pub fn new(
            main_hwnd: Option<*mut c_void>,
            cb: impl Fn(TrayAction) + Send + Sync + 'static,
        ) -> Self {
            let main_hw = main_hwnd.map(|p| p as isize).unwrap_or(0);
            let tray_hwnd = Arc::new(AtomicIsize::new(0));
            let tray_hwnd_clone = tray_hwnd.clone();
            let exited = Arc::new(std::sync::atomic::AtomicBool::new(false));
            let exited_clone = exited.clone();

            let _ = std::thread::Builder::new()
                .name("fw-tray".into())
                .spawn(move || unsafe {
                    let hinst = GetModuleHandleW(null());
                    let cls = wide("FreeWaveTrayWnd");
                    let wc = WNDCLASSW {
                        lpfnWndProc: Some(tray_wndproc),
                        hInstance: hinst,
                        lpszClassName: cls.as_ptr(),
                        ..zeroed()
                    };
                    RegisterClassW(&wc);
                    let title = wide("FreeWaveTray");
                    let hwnd = CreateWindowExW(
                        0,
                        cls.as_ptr(),
                        title.as_ptr(),
                        0,
                        0,
                        0,
                        0,
                        0,
                        null_mut(),
                        null_mut(),
                        hinst,
                        null(),
                    );
                    if hwnd.is_null() {
                        return;
                    }
                    tray_hwnd_clone.store(hwnd as isize, Ordering::Relaxed);
                    MEDIA_HOOK_TARGET_HWND.store(hwnd as isize, Ordering::Relaxed);

                    let mut hicon = LoadImageW(
                        hinst,
                        1 as *const u16,
                        IMAGE_ICON,
                        16,
                        16,
                        LR_DEFAULTCOLOR | LR_SHARED,
                    );
                    if hicon.is_null() {
                        hicon = LoadIconW(null_mut(), IDI_APPLICATION);
                    }
                    let taskbar_msg = RegisterWindowMessageW(wide("TaskbarCreated").as_ptr());
                    let hook = SetWindowsHookExW(WH_KEYBOARD_LL, Some(media_key_hook), hinst, 0);

                    TRAY_CTX.with(|c| {
                        *c.borrow_mut() = Some(TrayCtx {
                            main_hwnd: main_hw,
                            taskbar_msg,
                            hicon: hicon as isize,
                            hook,
                            icon_removed: false,
                            last_media_vk: 0,
                            last_media_ms: 0,
                            pending_media: None,
                            cb: Box::new(cb),
                        });
                    });

                    add_icon(hwnd, hicon);

                    let mut msg: MSG = zeroed();
                    while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }

                    MEDIA_HOOK_TARGET_HWND.store(0, Ordering::Relaxed);
                    let leftover = TRAY_CTX.with(|c| c.borrow_mut().take());
                    if let Some(st) = leftover {
                        if !st.hook.is_null() {
                            UnhookWindowsHookEx(st.hook);
                        }
                        if !st.icon_removed {
                            del_icon(hwnd);
                        }
                    }
                    exited_clone.store(true, Ordering::Release);
                });

            Self { tray_hwnd, exited }
        }
    }

    impl Drop for TrayController {
        fn drop(&mut self) {
            let hw = self.tray_hwnd.swap(0, Ordering::Relaxed);
            if hw != 0 {
                unsafe {
                    PostMessageW(hw as HWND, WM_CLOSE, 0, 0);
                }
                // Wait briefly for fw-tray to delete its icon & unhook before process exit
                for _ in 0..15 {
                    if self.exited.load(Ordering::Acquire) {
                        break;
                    }
                    std::thread::sleep(std::time::Duration::from_millis(10));
                }
            }
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use super::TrayAction;
    pub struct TrayController;
    impl TrayController {
        pub fn new(
            _main_hwnd: Option<*mut std::ffi::c_void>,
            _cb: impl Fn(TrayAction) + Send + Sync + 'static,
        ) -> Self {
            Self
        }
    }
}

pub use imp::TrayController;

#[cfg(test)]
mod tests {
    use super::{is_valid_saved_pos, should_resume_on_media_fallback, smtc_handled_since};

    #[test]
    fn saved_pos_rejects_minimized_sentinel() {
        assert!(!is_valid_saved_pos(-32000.0, -32000.0));
        assert!(!is_valid_saved_pos(f32::NAN, 100.0));
        assert!(is_valid_saved_pos(120.0, 80.0));
        assert!(is_valid_saved_pos(-1920.0, 0.0));
    }

    #[test]
    fn smtc_dedup_blocks_duplicate_fallback_within_window() {
        assert!(!smtc_handled_since(1000, 0));
        assert!(!smtc_handled_since(1000, 950));
        assert!(smtc_handled_since(1000, 1000));
        assert!(smtc_handled_since(1000, 1045));
    }

    #[test]
    fn media_resume_allows_recent_session_and_blocks_stale() {
        let now = 2_000_000;
        assert!(should_resume_on_media_fallback(now, now - 60_000, 0));
        assert!(should_resume_on_media_fallback(now, 0, now - 5 * 60_000));
        assert!(!should_resume_on_media_fallback(now, now - 20 * 60_000, 0));
        assert!(!should_resume_on_media_fallback(now, 0, 0));
    }
}
