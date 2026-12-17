//! A small per-login history. Never store prompts, session addresses or project contents.
use crate::session::{project_folder, DraftCopy, Mode};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fmt::Write as _,
    fs::{self, OpenOptions},
    io::{self, Read, Write},
    path::{Path, PathBuf},
};
use uuid::Uuid;

const LIMIT: usize = 6;
const MAX_BYTES: u64 = 128 * 1024;
const FILE: &str = "recent-v1.json";

#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Project {
    pub folder: PathBuf,
    pub mode: Mode,
}

fn local_dir(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.is_dir())
}

fn local_file(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.is_file())
}

impl Project {
    pub fn opened(path: &Path, mode: Mode) -> Option<Self> {
        let folder = project_folder(path, mode)?;
        Some(Self { folder, mode })
    }

    pub fn needs_picker(&self) -> bool {
        self.mode != Mode::Create && !self.saved()
    }

    fn listed(&self, directory: &Path) -> bool {
        // Keep disconnected volumes in history, but never recover a draft as a project.
        self.folder.is_absolute()
            && self.folder.file_name().is_some()
            && !self
                .folder
                .components()
                .any(|part| part == std::path::Component::ParentDir)
            && (self.mode != Mode::Create || self.available(directory))
    }

    fn available(&self, directory: &Path) -> bool {
        let folder = &self.folder;
        if !folder.is_absolute() || folder.file_name().is_none() {
            return false;
        }
        if self.mode == Mode::Create {
            return folder.try_exists().is_ok_and(|exists| !exists)
                && !folder.is_symlink()
                && project_folder(folder, Mode::Create).as_ref() == Some(folder)
                && has_draft(directory, folder);
        }
        self.saved()
    }

    fn saved(&self) -> bool {
        let folder = &self.folder;
        // A folder replaced by a link is no longer the project the user chose.
        if dunce::canonicalize(folder).as_ref().ok() != Some(folder) {
            return false;
        }
        match self.mode {
            Mode::Review => local_dir(&folder.join("runs")),
            Mode::Edit => local_file(&folder.join(".mango.json")),
            Mode::Create => false,
        }
    }
}

fn hex(bytes: &[u8]) -> String {
    let mut text = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        write!(text, "{byte:02x}").unwrap();
    }
    text
}

pub(super) fn draft_key(folder: &Path) -> Option<String> {
    // Mirrors DesktopTransport.start's path key.
    let hash = Sha256::digest(folder.to_str()?.as_bytes());
    Some(hex(&hash[..16]))
}

fn has_draft(directory: &Path, folder: &Path) -> bool {
    let Some(key) = draft_key(folder) else {
        return false;
    };
    let drafts = directory.join("drafts");
    let slot = drafts.join(key);
    local_dir(&drafts)
        && local_dir(&slot)
        && fs::symlink_metadata(slot.join("request.txt"))
            .is_ok_and(|m| m.is_file() && (1..=12000).contains(&m.len()))
}

pub struct Store {
    directory: PathBuf,
}

struct HistoryLock(fs::File);

impl Drop for HistoryLock {
    fn drop(&mut self) {
        // A concurrent fork can briefly retain the descriptor until exec.
        // Release our lock explicitly instead of waiting for the last close.
        let _ = self.0.unlock();
    }
}

impl Store {
    pub fn new(home: &Path) -> Self {
        Self {
            directory: home.join(".mango/desktop"),
        }
    }

    fn prepare(&self, create: bool) -> io::Result<()> {
        for path in [self.directory.parent().unwrap(), &self.directory] {
            if create && !path.try_exists()? {
                let mut builder = fs::DirBuilder::new();
                #[cfg(unix)]
                std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
                if let Err(err) = builder.create(path) {
                    if err.kind() != io::ErrorKind::AlreadyExists {
                        return Err(err);
                    }
                }
            }
            if !local_dir(path) {
                return Err(io::ErrorKind::InvalidInput.into());
            }
        }
        Ok(())
    }

    pub fn has_history(&self) -> bool {
        self.prepare(false).is_ok() && local_file(&self.directory.join(FILE))
    }

    pub fn list(&self) -> Vec<Project> {
        if !self.has_history() {
            return vec![];
        }
        let mut bytes = Vec::new();
        if fs::File::open(self.directory.join(FILE))
            .and_then(|f| f.take(MAX_BYTES + 1).read_to_end(&mut bytes))
            .is_err()
            || bytes.len() as u64 > MAX_BYTES
        {
            return vec![];
        }
        let mut projects = Vec::new();
        for item in serde_json::from_slice::<Vec<Project>>(&bytes)
            .unwrap_or_default()
            .into_iter()
            .take(LIMIT)
        {
            if !projects
                .iter()
                .any(|old: &Project| old.folder == item.folder)
                && item.listed(&self.directory)
            {
                projects.push(item);
            }
        }
        projects
    }

    pub fn remember(&self, project: Project) -> io::Result<Vec<Project>> {
        self.record(project, None)
    }

    pub fn record(&self, project: Project, previous: Option<&Project>) -> io::Result<Vec<Project>> {
        if !project.available(&self.directory) {
            return Ok(self.list());
        }
        let _lock = self.lock()?;
        if self.directory.join(FILE).is_symlink() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let mut projects = self.list();
        if let Some(old) = previous {
            // A different window may have cleared the list while the picker was open.
            if !projects.contains(old) || old.mode != project.mode || old.mode == Mode::Create {
                return Ok(projects);
            }
            if old.needs_picker() {
                projects.retain(|p| p != old);
            }
        }
        projects.retain(|old| old.folder != project.folder);
        projects.insert(0, project);
        projects.truncate(LIMIT);
        let data = serde_json::to_vec(&projects)?;
        if data.len() as u64 > MAX_BYTES {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let tmp = self.directory.join(format!(".recent-{}", Uuid::new_v4()));
        let file = private_file().create_new(true).open(&tmp)?;
        let write = |mut file: fs::File| -> io::Result<()> {
            file.write_all(&data)?;
            file.sync_all()
        };
        if let Err(err) = write(file).and_then(|_| fs::rename(&tmp, self.directory.join(FILE))) {
            let _ = fs::remove_file(&tmp);
            return Err(err);
        }
        Ok(projects)
    }

    pub fn draft_copy(&self, source: &Project, target: &Path) -> Option<DraftCopy> {
        if source.mode != Mode::Edit
            || !source.needs_picker()
            || self.prepare(false).is_err()
            || !has_draft(&self.directory, &source.folder)
        {
            return None;
        }
        let drafts = self.directory.join("drafts");
        let destination = drafts.join(draft_key(target)?);
        let file = destination.join("request.txt");
        if destination.is_symlink() || file.is_symlink() || file.try_exists().ok()? {
            return None;
        }
        // Bind the choice to the exact text present when the dialog appeared.
        // The service rechecks both slots under the existing draft locks.
        let slot = draft_key(&source.folder)?;
        let mut bytes = Vec::new();
        fs::File::open(drafts.join(&slot).join("request.txt"))
            .ok()?
            .take(12001)
            .read_to_end(&mut bytes)
            .ok()?;
        if !(1..=12000).contains(&bytes.len()) {
            return None;
        }
        let digest = hex(&Sha256::digest(&bytes));
        Some(DraftCopy { slot, digest })
    }

    pub fn clear(&self) -> io::Result<()> {
        let _lock = self.lock()?;
        match fs::remove_file(self.directory.join(FILE)) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
            result => result,
        }
    }

    fn lock(&self) -> io::Result<HistoryLock> {
        self.prepare(true)?;
        let path = self.directory.join("recent.lock");
        if path.is_symlink() || (path.exists() && !local_file(&path)) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let file = private_file().create(true).truncate(false).open(path)?;
        file.try_lock()?;
        Ok(HistoryLock(file))
    }
}

fn private_file() -> OpenOptions {
    let mut opts = OpenOptions::new();
    opts.write(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut opts, 0o600);
    opts
}
