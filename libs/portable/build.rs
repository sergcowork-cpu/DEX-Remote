fn main() {
    #[cfg(windows)]
    {
        use std::io::Write;
        let mut res = winres::WindowsResource::new();
        let version = (1_u64 << 48) | (2_u64 << 32);
        res.set_version_info(winres::VersionInfo::FILEVERSION, version)
            .set_version_info(winres::VersionInfo::PRODUCTVERSION, version)
            .set("FileVersion", "1.2.0.0")
            .set("ProductVersion", "1.2")
            .set("ProductName", "DEX Remote");
        res.set_icon("../../res/icon.ico")
            .set_language(winapi::um::winnt::MAKELANGID(
                winapi::um::winnt::LANG_ENGLISH,
                winapi::um::winnt::SUBLANG_ENGLISH_US,
            ))
            .set_manifest_file("../../res/manifest.xml");
        match res.compile() {
            Err(e) => {
                write!(std::io::stderr(), "{}", e).unwrap();
                std::process::exit(1);
            }
            Ok(_) => {}
        }
    }
}
