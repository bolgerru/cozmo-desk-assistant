//! Finds the web view that is part of Windows. That is done by a small library of Microsoft's, which is carried inside this program so that there is only one file to copy.

use std::{fs, mem::transmute, path::Path};

use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler;
use windows::{
    Win32::System::LibraryLoader::{GetProcAddress, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR, LOAD_LIBRARY_SEARCH_SYSTEM32, LoadLibraryExW},
    core::*,
};

const LIBRARY: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/WebView2Loader.dll"));

type Create = unsafe extern "system" fn(PCWSTR, PCWSTR, *mut std::ffi::c_void, *mut std::ffi::c_void) -> HRESULT;

/// Start a web view that keeps its things in this program's own folder. done is told when it's ready.
pub unsafe fn start(folder: &Path, done: &ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler) -> Result<()> {
    let at = folder.join("WebView2Loader.dll");
    if fs::read(&at).ok().as_deref() != Some(LIBRARY) {
        fs::write(&at, LIBRARY)?;
    }
    unsafe {
        let library = LoadLibraryExW(&HSTRING::from(at.as_path()), None, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32)?;
        let create = GetProcAddress(library, s!("CreateCoreWebView2EnvironmentWithOptions")).ok_or_else(Error::from_thread)?;
        let create: Create = transmute(create);
        create(PCWSTR::null(), PCWSTR(HSTRING::from(folder.join("web").as_path()).as_ptr()), std::ptr::null_mut(), done.as_raw()).ok()
    }
}
