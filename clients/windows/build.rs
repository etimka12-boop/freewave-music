fn main() {
    #[cfg(target_os = "windows")]
    {
        let mut res = winresource::WindowsResource::new();
        let icon_path = std::path::Path::new("icons/icon.ico");
        if icon_path.is_file() {
            res.set_icon(icon_path.to_str().unwrap_or_default());
        }
        res.set("ProductName", "FreeWave");
        res.set("FileDescription", "FreeWave Native Desktop Player");
        res.set("LegalCopyright", "FreeWave");
        let _ = res.compile();
    }
}
