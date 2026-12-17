//! A small per-login history. Never store prompts, session addresses or project contents.
use crate::session::Mode;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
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

fn destination(path: &Path) -> Option<PathBuf> {
    Some(
        dunce::canonicalize(path.parent()?)
            .ok()?
            .join(path.file_name()?),
    )
}

impl Project {
    pub fn opened(path: &Path, mode: Mode) -> Option<Self> {
        // The service accepts either a folder or its plan/state file.
        let root = if mode != Mode::Create && path.is_file() {
            path.parent()?
        } else {
            path
        };
        let folder = if mode == Mode::Create {
            destination(root)?
        } else {
            dunce::canonicalize(root).ok()?
        };
        folder.file_name()?;
        Some(Self { folder, mode })
    }

    fn available(&self, directory: &Path) -> bool {
        let folder = &self.folder;
        if !folder.is_absolute() || folder.file_name().is_none() {
            return false;
        }
        if self.mode == Mode::Create {
            return folder.try_exists().is_ok_and(|exists| !exists)
                && !folder.is_symlink()
                && destination(folder).as_ref() == Some(folder)
                && has_draft(directory, folder);
        }
        // A folder replaced by a link is no longer the project the user chose.
        if dunce::canonicalize(folder).as_ref().ok() != Some(folder) {
            return false;
        }
        match self.mode {
            Mode::Review => local_dir(&folder.join("runs")),
            Mode::Edit => local_file(&folder.join(".mango.json")),
            Mode::Create => unreachable!(),
        }
    }
}

pub(super) fn draft_key(folder: &Path) -> Option<String> {
    // Mirrors DesktopTransport.start's path key.
    let hash = Sha256::digest(folder.to_str()?.as_bytes());
    let key = u128::from_be_bytes(hash[..16].try_into().unwrap());
    Some(format!("{key:032x}"))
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
                && item.available(&self.directory)
            {
                projects.push(item);
            }
        }
        projects
    }

    pub fn remember(&self, project: Project) -> io::Result<Vec<Project>> {
        if !project.available(&self.directory) {
            return Ok(self.list());
        }
        let _lock = self.lock()?;
        if self.directory.join(FILE).is_symlink() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let mut projects = self.list();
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

    pub fn clear(&self) -> io::Result<()> {
        let _lock = self.lock()?;
        match fs::remove_file(self.directory.join(FILE)) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
            result => result,
        }
    }

    fn lock(&self) -> io::Result<fs::File> {
        self.prepare(true)?;
        let path = self.directory.join("recent.lock");
        if path.is_symlink() || (path.exists() && !local_file(&path)) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let file = private_file().create(true).truncate(false).open(path)?;
        file.try_lock()?;
        Ok(file)
    }
}

fn private_file() -> OpenOptions {
    let mut opts = OpenOptions::new();
    opts.write(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut opts, 0o600);
    opts
}
