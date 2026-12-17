//! The webview writes to an unused path. Only a completed download can replace
//! the user's file, even on WebKit where the completion event omits the path.
use crate::{session, Host};
use std::{
    collections::HashMap,
    fs, io,
    path::{Path, PathBuf},
    time::SystemTime,
};
use tauri::{webview::DownloadEvent, Manager, Url, Webview};
use uuid::Uuid;

const SAVE_FAILED: &str = "Couldn’t save this export. Choose another location and try again.";
const FILE_CHANGED: &str = "The destination changed while saving. Choose the file again.";

#[derive(PartialEq)]
struct Version {
    size: u64,
    modified: SystemTime,
    #[cfg(unix)]
    identity: (u64, u64),
}

fn version(path: &Path) -> Result<Option<Version>, &'static str> {
    let meta = match fs::symlink_metadata(path) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
        Ok(meta) if meta.is_file() && !meta.permissions().readonly() => meta,
        _ => return Err("Choose a writable file."),
    };
    Ok(Some(Version {
        size: meta.len(),
        modified: meta.modified().map_err(|_| SAVE_FAILED)?,
        #[cfg(unix)]
        identity: {
            use std::os::unix::fs::MetadataExt;
            (meta.dev(), meta.ino())
        },
    }))
}

struct Export {
    target: PathBuf,
    original: Option<Version>,
    staging: PathBuf,
}

impl Export {
    fn prepare(target: PathBuf) -> Result<Self, &'static str> {
        let name = target.file_name().ok_or(SAVE_FAILED)?;
        let original = version(&target)?;
        let folder = target.with_file_name(format!(".mango-export-{}", Uuid::new_v4()));
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        builder.create(&folder).map_err(|_| SAVE_FAILED)?;
        let staging = folder.join(name);
        Ok(Self {
            target,
            original,
            staging,
        })
    }

    fn publish(self) -> Result<(), &'static str> {
        let meta = fs::symlink_metadata(&self.staging).map_err(|_| SAVE_FAILED)?;
        if !meta.is_file() || meta.len() == 0 {
            return Err(SAVE_FAILED);
        }
        if version(&self.target)? != self.original {
            return Err(FILE_CHANGED);
        }
        if self.original.is_some() {
            // Both paths are on the destination volume. Never unlink the old file first.
            fs::rename(&self.staging, &self.target).map_err(|_| SAVE_FAILED)
        } else {
            // A new file may have appeared since the Save dialog closed.
            fs::hard_link(&self.staging, &self.target).map_err(|_| SAVE_FAILED)
        }
    }
}

impl Drop for Export {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.staging);
        let _ = fs::remove_dir(self.staging.parent().unwrap());
    }
}

// WebKit identifies a finished download by its original URL, including the
// unique object URL generated for each approved archive and offline review.
#[derive(Default)]
pub struct Pending(HashMap<Url, Export>);

impl Pending {
    fn begin(&mut self, url: Url, target: PathBuf) -> Result<PathBuf, &'static str> {
        if self.0.contains_key(&url) || self.0.values().any(|item| item.target == target) {
            return Err("That export is already being saved.");
        }
        let export = Export::prepare(target)?;
        let staging = export.staging.clone();
        self.0.insert(url, export);
        Ok(staging)
    }

    fn finish(&mut self, url: &Url, success: bool) -> Result<bool, &'static str> {
        // A canceled picker can also generate a failed download event.
        let Some(export) = self.0.remove(url) else {
            return Ok(true);
        };
        if !success {
            return Err(SAVE_FAILED);
        }
        export.publish()?;
        Ok(true)
    }

    pub fn clear(&mut self) {
        self.0.clear();
    }
}

fn request(view: &Webview, url: Url, destination: &mut PathBuf) -> Result<bool, &'static str> {
    let host = view.state::<Host>();
    let project = {
        let active = host.active.lock().unwrap();
        let Some(session) = active.as_ref() else {
            return Ok(false);
        };
        if !session::download(&session.root, &url, session.editable()) {
            return Ok(false);
        }
        session.project.clone()
    };
    let filename = session::export_filename(&url, destination);
    let mut dialog = rfd::FileDialog::new()
        .set_title("Save export")
        .set_file_name(&filename);
    #[cfg(not(target_os = "macos"))]
    {
        dialog = dialog.set_parent(&view.window());
    }
    // A clean account may not have a Downloads directory yet. In that case
    // the system picker otherwise defaults to the project we just opened.
    let project_dir = if project.is_file() {
        project.parent().unwrap_or(&project)
    } else {
        &project
    };
    if let Some(dir) = destination
        .parent()
        .filter(|p| p.is_dir() && !p.starts_with(project_dir))
        .or_else(|| project_dir.parent())
    {
        dialog = dialog.set_directory(dir);
    }
    let Some(chosen) = dialog.save_file() else {
        return Ok(false);
    };
    let target = session::export_destination(&project, &chosen)?;
    *destination = host.exports.lock().unwrap().begin(url, target)?;
    Ok(true)
}

pub fn handle(view: Webview, event: DownloadEvent<'_>) -> bool {
    let result = match event {
        DownloadEvent::Requested { url, destination } => request(&view, url, destination),
        DownloadEvent::Finished { url, success, .. } => {
            let host = view.state::<Host>();
            let mut pending = host.exports.lock().unwrap();
            pending.finish(&url, success)
        }
        _ => return true,
    };
    result.unwrap_or_else(|message| {
        // An unparented alert can block WebKit's download callback on macOS.
        let alert = rfd::AsyncMessageDialog::new()
            .set_parent(&view.window())
            .set_title("Mango")
            .set_description(message)
            .show();
        tauri::async_runtime::spawn(alert);
        false
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Folder(PathBuf);

    impl Folder {
        fn new() -> Self {
            let path = std::env::temp_dir().join(format!("mango-save-{}", Uuid::new_v4()));
            fs::create_dir(&path).unwrap();
            Self(path)
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn blob() -> Url {
        Url::parse(&format!("blob:http://127.0.0.1:44123/{}", Uuid::new_v4())).unwrap()
    }

    #[test]
    fn downloads_publish_once_and_in_any_order() {
        let folder = Folder::new();
        let archive = folder.0.join("Mángo 001.zip");
        let model = folder.0.join("assembly.step");
        let mut pending = Pending::default();
        let zip = blob();
        let step = Url::parse("http://127.0.0.1:44123/project/001/assembly.step").unwrap();
        fs::write(&archive, b"previous version").unwrap();
        let first = pending.begin(zip.clone(), archive.clone()).unwrap();
        assert!(pending.begin(zip.clone(), model.clone()).is_err());
        assert!(pending.begin(step.clone(), archive.clone()).is_err());
        let second = pending.begin(step.clone(), model.clone()).unwrap();
        fs::write(&first, b"new version").unwrap();
        fs::write(&second, b"model").unwrap();
        assert!(!model.exists());
        assert_eq!(fs::read(&archive).unwrap(), b"previous version");
        pending.finish(&step, true).unwrap();
        assert_eq!(fs::read(&model).unwrap(), b"model");
        assert_eq!(fs::read(&archive).unwrap(), b"previous version");
        pending.finish(&zip, true).unwrap();
        assert_eq!(fs::read(&archive).unwrap(), b"new version");
        assert_eq!(fs::read_dir(&folder.0).unwrap().count(), 2);
    }

    #[test]
    fn cancellation_failure_or_quit_preserves_original_and_removes_partials() {
        let folder = Folder::new();
        let target = folder.0.join("review.html");
        fs::write(&target, b"original").unwrap();
        let url = blob();
        let mut pending = Pending::default();
        // No request was accepted when the picker was canceled.
        assert!(pending.finish(&url, false).is_ok());
        for action in ["failure", "empty", "missing", "quit"] {
            let staging = pending.begin(url.clone(), target.clone()).unwrap();
            match action {
                "failure" => {
                    fs::write(&staging, b"partial").unwrap();
                    assert!(pending.finish(&url, false).is_err());
                }
                "quit" => {
                    fs::write(&staging, b"partial").unwrap();
                    pending.clear();
                }
                _ => {
                    if action == "empty" {
                        fs::write(&staging, b"").unwrap();
                    }
                    assert!(pending.finish(&url, true).is_err());
                }
            }
            assert_eq!(fs::read(&target).unwrap(), b"original");
            assert_eq!(fs::read_dir(&folder.0).unwrap().count(), 1);
        }
    }

    #[test]
    fn late_writers_keep_their_files() {
        let folder = Folder::new();
        let target = folder.0.join("report.csv");
        for version in ["created elsewhere", "changed again after confirmation"] {
            let export = Export::prepare(target.clone()).unwrap();
            fs::write(&export.staging, b"download").unwrap();
            fs::write(&target, version).unwrap();
            assert_eq!(export.publish(), Err(FILE_CHANGED));
            assert_eq!(fs::read_to_string(&target).unwrap(), version);
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_link_cannot_redirect_an_export_into_the_project() {
        use std::os::unix::fs::symlink;
        let folder = Folder::new();
        let project = folder.0.join("project");
        fs::create_dir(&project).unwrap();
        let plan = project.join("plan.json");
        fs::write(&plan, b"untouched").unwrap();
        let alias = folder.0.join("alias");
        symlink(&project, &alias).unwrap();
        assert!(session::export_destination(&project, &alias.join("plan.json")).is_err());
        let target = folder.0.join("export");
        let export = Export::prepare(target.clone()).unwrap();
        fs::write(&export.staging, b"download").unwrap();
        symlink(&plan, &target).unwrap();
        assert!(export.publish().is_err());
        assert_eq!(fs::read(&plan).unwrap(), b"untouched");
    }
}
