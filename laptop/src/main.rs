//! Jarvis on a Windows laptop. The same page as the phone app, in a small native window.
//!
//! It uses the web view that is part of Windows 11, so nothing else has to be installed or kept up to date, and what the app can do on the phone it can do here at once.
//! What this adds: a tray icon, Ctrl+Alt+J from anywhere, and as good as no work for the laptop while it's out of sight. The web view is only there while it is wanted.
//!
//! It only ever opens the one address it was given, over Tailscale. A link to anywhere else opens in the usual browser.

#![windows_subsystem = "windows"]

mod address;
mod loader;

use std::{cell::RefCell, ffi::c_void, fs, mem::size_of, path::PathBuf, ptr::null_mut};

use address::{belongs, tidy};
use webview2_com::{
    CreateCoreWebView2ControllerCompletedHandler, CreateCoreWebView2EnvironmentCompletedHandler, ExecuteScriptCompletedHandler, Microsoft::Web::WebView2::Win32::*,
    NavigationCompletedEventHandler, NavigationStartingEventHandler, NewWindowRequestedEventHandler, PermissionRequestedEventHandler, ProcessFailedEventHandler, TrySuspendCompletedHandler,
    WebMessageReceivedEventHandler, take_pwstr,
};
use windows::{
    Win32::{
        Foundation::*,
        Graphics::{Dwm::*, Gdi::*},
        System::{Com::*, LibraryLoader::GetModuleHandleW, Registry::*, Threading::CreateMutexW},
        UI::{HiDpi::*, Input::KeyboardAndMouse::*, Shell::*, WindowsAndMessaging::*},
    },
    core::*,
};

const CLASS: PCWSTR = w!("JarvisLaptop");
const RUN: PCWSTR = w!(r"Software\Microsoft\Windows\CurrentVersion\Run");
const TRAY: u32 = WM_APP + 1; // something was done to the tray icon
const SHOW: u32 = WM_APP + 2; // it was started a second time
const HOTKEY: i32 = 1;
const SLEEP: usize = 1; // timers
const RETRY: usize = 2;
const CLOSE: usize = 3;
const CLOSE_MS: u32 = 15 * 60 * 1000; // hidden this long, the web view goes altogether. It takes about a second to come back
const OPEN: usize = 1; // what is in the menu
const STARTUP: usize = 2;
const ADDRESS: usize = 3;
const QUIT: usize = 4;
const FACE: u32 = 0x0013_110E; // the page's own dark, as Windows writes colours: blue, green, red

#[derive(Default)]
struct App {
    view: Option<ICoreWebView2Controller>,
    starting: bool,
    address: Option<String>, // "https://name.ts.net", with nothing after it
    inside: bool,            // showing one of our own pages, which may talk to us
    ask: bool,               // go to the question box once the page is there
}

thread_local!(static APP: RefCell<App> = RefCell::default());

/// The app's state, for as short as possible: Windows can call back into this program in the middle of almost anything.
fn app<T>(with: impl FnOnce(&mut App) -> T) -> T {
    APP.with(|a| with(&mut a.borrow_mut()))
}

fn page() -> Option<ICoreWebView2> {
    app(|a| a.view.clone()).and_then(|v| unsafe { v.CoreWebView2() }.ok())
}

fn folder() -> PathBuf {
    PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap_or_default()).join("Jarvis")
}

/// The address kept from before, or the one in a file beside the program, so that it can be handed over ready to use.
fn kept_address() -> Option<String> {
    let beside = std::env::current_exe().ok().and_then(|p| Some(p.parent()?.join("jarvis-address.txt")));
    [Some(folder().join("address.txt")), beside].into_iter().flatten().find_map(|p| tidy(&fs::read_to_string(p).ok()?))
}

fn main() {
    if let Err(e) = unsafe { run() } {
        unsafe { MessageBoxW(None, &HSTRING::from(format!("Jarvis couldn't start.\n\n{}", e.message())), w!("Jarvis"), MB_ICONERROR) };
    }
}

unsafe fn run() -> Result<()> {
    unsafe {
        let _only = CreateMutexW(None, false, w!("Local\\JarvisLaptop"))?;
        if GetLastError() == ERROR_ALREADY_EXISTS {
            if let Ok(other) = FindWindowW(CLASS, None) {
                let _ = AllowSetForegroundWindow(ASFW_ANY);
                let _ = PostMessageW(Some(other), SHOW, WPARAM(0), LPARAM(0));
            }
            return Ok(());
        }
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok()?;
        let _ = fs::create_dir_all(folder());
        app(|a| a.address = kept_address());

        let me: HINSTANCE = GetModuleHandleW(None)?.into();
        let icon = LoadIconW(Some(me), PCWSTR(1 as _))?;
        RegisterClassW(&WNDCLASSW { lpfnWndProc: Some(window), hInstance: me, lpszClassName: CLASS, hIcon: icon, hCursor: LoadCursorW(None, IDC_ARROW)?, hbrBackground: CreateSolidBrush(COLORREF(FACE)), ..Default::default() });
        let hwnd = CreateWindowExW(WINDOW_EX_STYLE(0), CLASS, w!("Jarvis"), WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, 460, 900, None, None, Some(me), None)?;
        for (what, value) in [(DWMWA_USE_IMMERSIVE_DARK_MODE, 1), (DWMWA_CAPTION_COLOR, FACE), (DWMWA_TEXT_COLOR, 0x00F1_F1EE)] {
            let _ = DwmSetWindowAttribute(hwnd, what, &value as *const u32 as *const c_void, 4);
        }
        put_back(hwnd);
        tray(hwnd, NIM_ADD);
        let _ = RegisterHotKey(Some(hwnd), HOTKEY, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, b'J' as u32); // if another program has it, the tray icon still works
        if !std::env::args().any(|a| a == "--hidden") {
            show(hwnd);
        }

        let mut m = MSG::default();
        while GetMessageW(&mut m, None, 0, 0).as_bool() {
            let _ = TranslateMessage(&m);
            DispatchMessageW(&m);
        }
        Ok(())
    }
}

// The window.

unsafe extern "system" fn window(hwnd: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe {
        match message {
            WM_SIZE => {
                if w.0 as u32 == SIZE_MINIMIZED {
                    doze(hwnd);
                } else {
                    fit(hwnd);
                    if IsWindowVisible(hwnd).as_bool() {
                        wake(hwnd);
                        start(hwnd); // if it was closed meanwhile
                    }
                }
            }
            WM_MOVE => {
                if let Some(v) = app(|a| a.view.clone()) {
                    let _ = v.NotifyParentWindowPositionChanged();
                }
            }
            WM_SETFOCUS => {
                if let Some(v) = app(|a| a.view.clone()) {
                    let _ = v.MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
                }
            }
            WM_GETMINMAXINFO => {
                let scale = |n: i32| n * GetDpiForWindow(hwnd).max(96) as i32 / 96;
                (*(l.0 as *mut MINMAXINFO)).ptMinTrackSize = POINT { x: scale(350), y: scale(480) };
            }
            WM_DPICHANGED => {
                let r = *(l.0 as *const RECT);
                let _ = SetWindowPos(hwnd, None, r.left, r.top, r.right - r.left, r.bottom - r.top, SWP_NOZORDER | SWP_NOACTIVATE);
            }
            WM_CLOSE => hide(hwnd), // it stays by the clock. Quit is in the tray icon's menu
            WM_HOTKEY => {
                if IsWindowVisible(hwnd).as_bool() && GetForegroundWindow() == hwnd {
                    hide(hwnd);
                } else {
                    app(|a| a.ask = true);
                    show(hwnd);
                }
            }
            SHOW => show(hwnd),
            TRAY => match l.0 as u32 {
                WM_LBUTTONUP => show(hwnd),
                WM_RBUTTONUP | WM_CONTEXTMENU => menu(hwnd),
                _ => {}
            },
            WM_TIMER => match w.0 {
                SLEEP => {
                    let _ = KillTimer(Some(hwnd), SLEEP);
                    if let Some(p) = page().filter(|_| !IsWindowVisible(hwnd).as_bool() || IsIconic(hwnd).as_bool()).and_then(|p| p.cast::<ICoreWebView2_3>().ok()) {
                        let _ = p.TrySuspend(&TrySuspendCompletedHandler::create(Box::new(|_, _| Ok(()))));
                    }
                }
                CLOSE => {
                    let _ = KillTimer(Some(hwnd), CLOSE);
                    if !IsWindowVisible(hwnd).as_bool() || IsIconic(hwnd).as_bool() {
                        app(|a| a.starting = false);
                        if let Some(v) = app(|a| a.view.take()) {
                            let _ = v.Close();
                        }
                    }
                }
                _ => {
                    let _ = KillTimer(Some(hwnd), RETRY);
                    if IsWindowVisible(hwnd).as_bool() && !IsIconic(hwnd).as_bool() {
                        go();
                    }
                }
            },
            WM_QUERYENDSESSION => return LRESULT(1),
            WM_ENDSESSION => keep_place(hwnd),
            WM_DESTROY => {
                keep_place(hwnd);
                tray(hwnd, NIM_DELETE);
                if let Some(v) = app(|a| a.view.take()) {
                    let _ = v.Close();
                }
                PostQuitMessage(0);
            }
            m if m != 0 && m == RegisterWindowMessageW(w!("TaskbarCreated")) => tray(hwnd, NIM_ADD), // Explorer has restarted
            _ => return DefWindowProcW(hwnd, message, w, l),
        }
        LRESULT(0)
    }
}

unsafe fn show(hwnd: HWND) {
    unsafe {
        let _ = ShowWindow(hwnd, if IsIconic(hwnd).as_bool() { SW_RESTORE } else { SW_SHOW });
        let _ = SetForegroundWindow(hwnd);
        wake(hwnd);
        start(hwnd);
        if app(|a| a.view.is_some() && a.inside && a.address.is_some()) {
            go();
        }
        ask();
    }
}

unsafe fn hide(hwnd: HWND) {
    unsafe {
        keep_place(hwnd);
        let _ = ShowWindow(hwnd, SW_HIDE);
        doze(hwnd);
    }
}

/// Out of sight: it stops drawing at once, and a few seconds later its web view is put to sleep and gives memory back.
unsafe fn doze(hwnd: HWND) {
    unsafe {
        if let Some(v) = app(|a| a.view.clone()) {
            let _ = v.SetIsVisible(false);
            if let Some(p) = page().and_then(|p| p.cast::<ICoreWebView2_19>().ok()) {
                let _ = p.SetMemoryUsageTargetLevel(COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_LOW);
            }
            SetTimer(Some(hwnd), SLEEP, 5000, None);
            SetTimer(Some(hwnd), CLOSE, CLOSE_MS, None);
        }
    }
}

unsafe fn wake(hwnd: HWND) {
    unsafe {
        let _ = KillTimer(Some(hwnd), SLEEP);
        let _ = KillTimer(Some(hwnd), CLOSE);
        if let Some(v) = app(|a| a.view.clone()) {
            if let Some(p) = page() {
                if let Ok(p) = p.cast::<ICoreWebView2_3>() {
                    let _ = p.Resume();
                }
                if let Ok(p) = p.cast::<ICoreWebView2_19>() {
                    let _ = p.SetMemoryUsageTargetLevel(COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL_NORMAL);
                }
            }
            let _ = v.SetIsVisible(true); // the page reads everything again when it comes back into sight
        }
    }
}

unsafe fn fit(hwnd: HWND) {
    unsafe {
        let mut r = RECT::default();
        if GetClientRect(hwnd, &mut r).is_ok()
            && let Some(v) = app(|a| a.view.clone())
        {
            let _ = v.SetBounds(r);
        }
    }
}

/// Where the window was last time, if that is still on a screen. Otherwise the shape of a phone, by the clock.
unsafe fn put_back(hwnd: HWND) {
    unsafe {
        let old: Vec<i32> = fs::read_to_string(folder().join("window.txt")).unwrap_or_default().split_whitespace().filter_map(|n| n.parse().ok()).collect();
        if let [x, y, wide, high] = old[..] {
            let r = RECT { left: x, top: y, right: x.saturating_add(wide), bottom: y.saturating_add(high) };
            if wide > 200 && high > 200 && !MonitorFromRect(&r, MONITOR_DEFAULTTONULL).is_invalid() {
                let _ = SetWindowPos(hwnd, None, x, y, wide, high, SWP_NOZORDER | SWP_NOACTIVATE);
                return;
            }
        }
        let mut screen = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
        if GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTOPRIMARY), &mut screen).as_bool() {
            let scale = |n: i32| n * GetDpiForWindow(hwnd).max(96) as i32 / 96;
            let (r, gap) = (screen.rcWork, scale(16));
            let (wide, high) = (scale(460), scale(900).min(r.bottom - r.top - 2 * gap));
            let _ = SetWindowPos(hwnd, None, r.right - wide - gap, r.bottom - high - gap, wide, high, SWP_NOZORDER | SWP_NOACTIVATE);
        }
    }
}

unsafe fn keep_place(hwnd: HWND) {
    unsafe {
        let mut r = RECT::default();
        if !IsIconic(hwnd).as_bool() && !IsZoomed(hwnd).as_bool() && GetWindowRect(hwnd, &mut r).is_ok() {
            let _ = fs::write(folder().join("window.txt"), format!("{} {} {} {}", r.left, r.top, r.right - r.left, r.bottom - r.top));
        }
    }
}

// By the clock.

unsafe fn tray(hwnd: HWND, what: NOTIFY_ICON_MESSAGE) {
    unsafe {
        let me: HINSTANCE = GetModuleHandleW(None).unwrap_or_default().into();
        let small = LoadImageW(Some(me), PCWSTR(1 as _), IMAGE_ICON, GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), LR_SHARED).unwrap_or_default();
        let mut icon = NOTIFYICONDATAW { cbSize: size_of::<NOTIFYICONDATAW>() as u32, hWnd: hwnd, uID: 1, uFlags: NIF_MESSAGE | NIF_ICON | NIF_TIP, uCallbackMessage: TRAY, hIcon: HICON(small.0), ..Default::default() };
        for (to, from) in icon.szTip.iter_mut().zip("Jarvis (Ctrl+Alt+J)".encode_utf16()) {
            *to = from;
        }
        let _ = Shell_NotifyIconW(what, &icon);
    }
}

unsafe fn menu(hwnd: HWND) {
    unsafe {
        let Ok(m) = CreatePopupMenu() else { return };
        let _ = AppendMenuW(m, MF_STRING, OPEN, w!("Open\tCtrl+Alt+J"));
        let _ = AppendMenuW(m, if at_startup(None) { MF_STRING | MF_CHECKED } else { MF_STRING }, STARTUP, w!("Start with Windows"));
        let _ = AppendMenuW(m, MF_STRING, ADDRESS, w!("Change the address"));
        let _ = AppendMenuW(m, MF_SEPARATOR, 0, None);
        let _ = AppendMenuW(m, MF_STRING, QUIT, w!("Quit"));
        let _ = SetMenuDefaultItem(m, OPEN as u32, 0);
        let mut at = POINT::default();
        let _ = GetCursorPos(&mut at);
        let _ = SetForegroundWindow(hwnd); // otherwise the menu stays when something else is clicked
        let chosen = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON, at.x, at.y, None, hwnd, None).0 as usize;
        let _ = DestroyMenu(m);
        match chosen {
            OPEN => show(hwnd),
            STARTUP => {
                at_startup(Some(!at_startup(None)));
            }
            ADDRESS => {
                show(hwnd);
                inside("setup");
            }
            QUIT => {
                let _ = DestroyWindow(hwnd);
            }
            _ => {}
        }
    }
}

/// Whether Windows starts it when you sign in, after setting it if asked to. It then waits by the clock without a window.
unsafe fn at_startup(set: Option<bool>) -> bool {
    unsafe {
        match set {
            Some(true) => {
                let words: Vec<u16> = format!("\"{}\" --hidden\0", std::env::current_exe().unwrap_or_default().display()).encode_utf16().collect();
                let _ = RegSetKeyValueW(HKEY_CURRENT_USER, RUN, w!("Jarvis"), REG_SZ.0, Some(words.as_ptr() as *const c_void), (words.len() * 2) as u32);
            }
            Some(false) => {
                let _ = RegDeleteKeyValueW(HKEY_CURRENT_USER, RUN, w!("Jarvis"));
            }
            None => {}
        }
        RegGetValueW(HKEY_CURRENT_USER, RUN, w!("Jarvis"), RRF_RT_REG_SZ, None, None, None).is_ok()
    }
}

// The web view.

/// Start it, unless it's there or on its way.
unsafe fn start(hwnd: HWND) {
    unsafe {
        if app(|a| std::mem::replace(&mut a.starting, true)) {
            return;
        }
        let made = loader::start(
            &folder(),
            &CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |done, environment| {
                let made = done.and_then(|()| {
                    environment.ok_or(Error::from(E_POINTER))?.CreateCoreWebView2Controller(
                        hwnd,
                        &CreateCoreWebView2ControllerCompletedHandler::create(Box::new(move |done, view| {
                            let made = done.and_then(|()| set_up(hwnd, view.ok_or(Error::from(E_POINTER))?));
                            made.inspect_err(|e| trouble(hwnd, e))
                        })),
                    )
                });
                made.inspect_err(|e| trouble(hwnd, e))
            })),
        );
        if let Err(e) = made {
            trouble(hwnd, &e);
        }
    }
}

/// The web view didn't start. Opening Jarvis again has another go at it.
fn trouble(hwnd: HWND, e: &Error) {
    app(|a| (a.view, a.starting) = (None, false));
    let missing = e.code() == HRESULT::from_win32(ERROR_FILE_NOT_FOUND.0);
    let words = if missing { "Jarvis needs Microsoft Edge WebView2, which is normally part of Windows 11.\n\nGet the Evergreen Runtime for ARM64 from Microsoft, then open Jarvis again.".to_string() } else { format!("Jarvis couldn't open its window. Try again.\n\n{}", e.message()) };
    unsafe { MessageBoxW(Some(hwnd), &HSTRING::from(words), w!("Jarvis"), MB_ICONINFORMATION) };
}

unsafe fn set_up(hwnd: HWND, view: ICoreWebView2Controller) -> Result<()> {
    unsafe {
        let page = view.CoreWebView2()?;
        if let Ok(v) = view.cast::<ICoreWebView2Controller2>() {
            let _ = v.SetDefaultBackgroundColor(COREWEBVIEW2_COLOR { A: 255, R: 0x0E, G: 0x11, B: 0x13 }); // no white flash
        }
        let set = page.Settings()?;
        set.SetAreDevToolsEnabled(false)?;
        set.SetIsStatusBarEnabled(false)?;
        set.SetAreHostObjectsAllowed(false)?;
        if let Ok(s) = set.cast::<ICoreWebView2Settings4>() {
            let _ = s.SetIsPasswordAutosaveEnabled(false);
            let _ = s.SetIsGeneralAutofillEnabled(false);
        }
        let mut token = 0;
        page.add_NavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(|_, about| {
                let about = about.ok_or(Error::from(E_POINTER))?;
                let to = words(|p| about.Uri(p));
                // Ours come as data or about:blank, and only right after inside() asked for one
                let ours = app(|a| a.address.as_deref().is_some_and(|home| belongs(&to, home)) || a.inside && (to.starts_with("data:text/html") || to == "about:blank"));
                if !ours {
                    about.SetCancel(true)?;
                    outside(&to);
                }
                Ok(())
            })),
            &mut token,
        )?;
        page.add_NewWindowRequested(
            &NewWindowRequestedEventHandler::create(Box::new(|_, about| {
                let about = about.ok_or(Error::from(E_POINTER))?;
                about.SetHandled(true)?;
                outside(&words(|p| about.Uri(p)));
                Ok(())
            })),
            &mut token,
        )?;
        page.add_PermissionRequested(
            &PermissionRequestedEventHandler::create(Box::new(|_, about| about.ok_or(Error::from(E_POINTER))?.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY))), // it asks for none
            &mut token,
        )?;
        page.add_NavigationCompleted(
            &NavigationCompletedEventHandler::create(Box::new(move |_, about| {
                let about = about.ok_or(Error::from(E_POINTER))?;
                let (mut well, mut why) = (BOOL(0), COREWEBVIEW2_WEB_ERROR_STATUS::default());
                about.IsSuccess(&mut well)?;
                about.WebErrorStatus(&mut why)?;
                if app(|a| a.inside) {
                    return Ok(());
                }
                if well.as_bool() {
                    ask();
                } else if why != COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED {
                    inside("away");
                    SetTimer(Some(hwnd), RETRY, 8000, None);
                }
                Ok(())
            })),
            &mut token,
        )?;
        page.add_WebMessageReceived(
            &WebMessageReceivedEventHandler::create(Box::new(|_, about| {
                let about = about.ok_or(Error::from(E_POINTER))?;
                if !app(|a| a.inside) {
                    return Ok(()); // only our own pages have anything to say
                }
                let said = words(|p| about.TryGetWebMessageAsString(p));
                match said.split_once(' ') {
                    Some(("address", typed)) => match tidy(typed) {
                        Some(found) => {
                            let _ = fs::write(folder().join("address.txt"), &found);
                            app(|a| a.address = Some(found));
                            go();
                        }
                        None => inside("bad"),
                    },
                    _ if said == "again" => go(),
                    _ if said == "other" => inside("setup"),
                    _ => {}
                }
                Ok(())
            })),
            &mut token,
        )?;
        page.add_ProcessFailed(
            &ProcessFailedEventHandler::create(Box::new(move |_, about| {
                let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
                about.ok_or(Error::from(E_POINTER))?.ProcessFailedKind(&mut kind)?;
                if kind == COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED {
                    app(|a| (a.view, a.starting) = (None, false)); // it's all gone, so it's made afresh the next time it's shown
                    if IsWindowVisible(hwnd).as_bool() {
                        let _ = PostMessageW(Some(hwnd), SHOW, WPARAM(0), LPARAM(0));
                    }
                } else if kind == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED {
                    SetTimer(Some(hwnd), RETRY, 500, None);
                }
                Ok(())
            })),
            &mut token,
        )?;
        app(|a| a.view = Some(view.clone()));
        fit(hwnd);
        view.SetIsVisible(IsWindowVisible(hwnd).as_bool())?;
        go();
        let _ = view.MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
        Ok(())
    }
}

/// To the app, or to the question where it is.
unsafe fn go() {
    match (page(), app(|a| a.address.clone())) {
        (Some(p), Some(home)) => {
            app(|a| a.inside = false);
            let _ = unsafe { p.Navigate(&HSTRING::from(format!("{home}/"))) };
        }
        (Some(_), None) => unsafe { inside("setup") },
        _ => {}
    }
}

/// One of the two pages that are part of this program: which is "setup", "bad" (setup, with a complaint) or "away".
unsafe fn inside(which: &str) {
    if let Some(p) = page() {
        let old = app(|a| {
            a.inside = true;
            a.address.clone()
        });
        let old = old.unwrap_or_default().replace("https://", ""); // tidy() let nothing through that could end the script's quotes
        let html = include_str!("inside.html").replace("{{WHICH}}", which).replace("{{ADDRESS}}", &old);
        let _ = unsafe { p.NavigateToString(&HSTRING::from(html)) };
    }
}

/// After Ctrl+Alt+J, straight to the question box.
unsafe fn ask() {
    if let Some(p) = page()
        && app(|a| !a.inside && std::mem::take(&mut a.ask))
    {
        let _ = unsafe { p.ExecuteScript(w!("location.hash = 'ask'"), &ExecuteScriptCompletedHandler::create(Box::new(|_, _| Ok(())))) };
    }
}

/// Any other address goes to the usual browser, and only if it is a web page.
fn outside(to: &str) {
    if to.starts_with("https://") || to.starts_with("http://") {
        unsafe { ShellExecuteW(None, w!("open"), &HSTRING::from(to), None, None, SW_SHOWNORMAL) };
    }
}

/// Words the web view hands over, which have to be given back to Windows after reading.
fn words(get: impl FnOnce(*mut PWSTR) -> Result<()>) -> String {
    let mut p = PWSTR(null_mut());
    if get(&mut p).is_err() || p.is_null() {
        return String::new();
    }
    take_pwstr(p)
}
