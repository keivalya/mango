//! One child per project. Only the host holds the write end of its control pipe.
use std::{
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, ChildStdout, Command, Stdio},
    sync::{mpsc, Arc},
    thread,
    time::{Duration, Instant},
};
use tauri::Url;

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    Review,
    Edit,
    Create,
}

#[derive(Debug, PartialEq)]
pub enum Failure {
    Project,
    Unsupported,
    Exists,
    Busy,
    Draft,
    Service,
}

struct Process(Child);

impl Drop for Process {
    fn drop(&mut self) {
        // A normal shutdown is EOF. Only terminate our own child if it stops responding.
        drop(self.0.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.0.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

pub struct Session {
    _process: Process,
    pub root: Url,
    pub project: PathBuf,
    pub mode: Mode,
    pub directory: Option<Arc<same_file::Handle>>,
}

impl Session {
    pub fn bind_directory(&mut self) {
        self.directory = same_file::Handle::from_path(&self.project)
            .ok()
            .map(Arc::new);
    }

    pub fn editable(&self) -> bool {
        matches!(self.mode, Mode::Edit | Mode::Create)
    }
}

// Accept only the literal loopback address and path format produced by studio.server.
fn endpoint(line: &str) -> Result<Url, Failure> {
    let raw = line.trim_end_matches(['\r', '\n']);
    match raw {
        "unavailable" => return Err(Failure::Project),
        "unsupported" => return Err(Failure::Unsupported),
        "exists" => return Err(Failure::Exists),
        "busy" => return Err(Failure::Busy),
        "draft" => return Err(Failure::Draft),
        _ => {}
    }
    let url = Url::parse(raw).map_err(|_| Failure::Service)?;
    let port = url
        .port()
        .filter(|&port| port > 0)
        .ok_or(Failure::Service)?;
    let token = url.path().trim_matches('/');
    if token.len() != 32
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        || raw != format!("http://127.0.0.1:{port}/{token}/")
    {
        return Err(Failure::Service);
    }
    Ok(url)
}

pub fn allowed(root: &Url, target: &Url) -> bool {
    // Studio uses relative download links. API calls and subresources need no navigation grants.
    if root == target {
        return true;
    }
    let Some(relative) = target.as_str().strip_prefix(root.as_str()) else {
        return false;
    };
    let Some((run, file)) = relative.split_once('/') else {
        return false;
    };
    !run.is_empty()
        && run.bytes().all(|b| b.is_ascii_digit())
        && matches!(
            file,
            "manifest.json"
                | "assembly.step"
                | "costs.csv"
                | "energy.csv"
                | "connections.csv"
                | "balance.json"
                | "quantities.csv"
        )
}

pub fn download(root: &Url, target: &Url, editing: bool) -> bool {
    // Verified exports are generated in the current Studio page as object URLs.
    (root != target && allowed(root, target))
        || (editing && target.scheme() == "blob" && target.origin() == root.origin())
}

pub fn export_filename(target: &Url, suggested: &Path) -> String {
    if target.scheme() == "http" {
        if let Some(name) = target
            .path_segments()
            .and_then(|mut segments| segments.next_back())
            .filter(|name| {
                !name.is_empty()
                    && *name != "."
                    && *name != ".."
                    && !name.contains(['/', '\\', '\0'])
            })
        {
            return name.to_owned();
        }
    }
    suggested
        .file_name()
        .and_then(|name| name.to_str())
        .filter(|name| {
            !name.is_empty() && *name != "." && *name != ".." && !name.contains(['/', '\\', '\0'])
        })
        .unwrap_or("export")
        .to_owned()
}

pub fn export_destination(project: &Path, chosen: &Path) -> Result<PathBuf, &'static str> {
    if !chosen.is_absolute() {
        return Err("Choose a local destination folder.");
    }
    let name = chosen
        .file_name()
        .filter(|n| !n.is_empty() && *n != "." && *n != "..")
        .ok_or("Choose a valid filename.")?;
    let parent = chosen
        .parent()
        .ok_or("Choose a local destination folder.")?;
    let canonical_parent =
        std::fs::canonicalize(parent).map_err(|_| "Choose an existing destination folder.")?;
    let project_dir = if project.is_file() {
        project.parent().unwrap_or(project)
    } else {
        project
    };
    let canonical_project = std::fs::canonicalize(project_dir).unwrap_or_else(|_| {
        project_dir
            .parent()
            .and_then(|parent| std::fs::canonicalize(parent).ok())
            .and_then(|parent| project_dir.file_name().map(|name| parent.join(name)))
            .unwrap_or_else(|| project_dir.to_path_buf())
    });
    if canonical_parent == canonical_project || canonical_parent.starts_with(&canonical_project) {
        return Err(
            "Save exports outside the project folder so saved runs and approvals stay unchanged.",
        );
    }
    let target = canonical_parent.join(name);
    if let Ok(meta) = std::fs::symlink_metadata(&target) {
        if !meta.file_type().is_file() {
            return Err("Choose a regular file destination.");
        }
    }
    Ok(target)
}

impl Session {
    pub fn open(
        python: &Path,
        project: &Path,
        mode: Mode,
        draft: Option<&DraftCopy>,
    ) -> Result<(Self, BufReader<ChildStdout>), Failure> {
        let path = project.to_str().ok_or(Failure::Project)?;
        let request = match mode {
            Mode::Create => {
                serde_json::to_vec(&serde_json::json!({"mode": "create", "project": path}))
            }
            Mode::Edit => {
                let mut request = serde_json::json!({"mode": "edit", "project": path});
                if let Some(copy) = draft {
                    request["copy_draft"] = serde_json::json!(copy);
                }
                serde_json::to_vec(&request)
            }
            Mode::Review => serde_json::to_vec(path),
        }
        .map_err(|_| Failure::Project)?;
        if request.len() >= 65536 {
            return Err(Failure::Project);
        }
        let mut cmd = Command::new(python);
        if mode == Mode::Create {
            cmd.env("MANGO_DESKTOP_CREATED_EVENT", "1");
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let mut process = Process(
            cmd.args(["-I", "-B", "-m", "mango.desktop"])
                .current_dir(python.parent().ok_or(Failure::Service)?)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .spawn()
                .map_err(|_| Failure::Service)?,
        );
        let output = process.0.stdout.take().ok_or(Failure::Service)?;
        let mut input = process.0.stdin.take().ok_or(Failure::Service)?;
        let (send, receive) = mpsc::sync_channel(1);
        // Bound both the write and the first reply, even if the interpreter stalls at startup.
        thread::spawn(move || {
            let mut output = BufReader::new(output);
            let mut line = String::new();
            if input
                .write_all(&request)
                .and_then(|_| input.write_all(b"\n"))
                .is_ok()
                && output.by_ref().take(256).read_line(&mut line).is_ok()
                && line.ends_with('\n')
            {
                let _ = send.send((input, output, endpoint(&line)));
            }
        });
        let (input, output, root) = receive
            .recv_timeout(Duration::from_secs(15))
            .map_err(|_| Failure::Service)?;
        process.0.stdin = Some(input);
        let mut session = Session {
            _process: process,
            root: root?,
            project: project_folder(project, mode).ok_or(Failure::Project)?,
            mode,
            directory: None,
        };
        if mode != Mode::Create {
            session.bind_directory();
        }
        Ok((session, output))
    }
}

#[derive(serde::Serialize)]
pub struct DraftCopy {
    pub slot: String,
    pub digest: String,
}

// Use the service's project root even if the user chose a plan or state file.
// New designs don't own their destination until the service confirms admission.
pub fn project_folder(path: &Path, mode: Mode) -> Option<PathBuf> {
    let folder = if mode == Mode::Create {
        dunce::canonicalize(path.parent()?)
            .ok()?
            .join(path.file_name()?)
    } else {
        let root = if path.is_file() { path.parent()? } else { path };
        dunce::canonicalize(root).ok()?
    };
    folder.file_name()?;
    Some(folder)
}

#[cfg(test)]
mod tests {
    use super::*;

    const ROOT: &str = "http://127.0.0.1:44123/abcdefghijklmnopqrstuvwxY0_1-234/";

    #[test]
    fn only_a_canonical_session_can_become_a_window() {
        assert!(endpoint(ROOT).is_ok());
        assert_eq!(endpoint("unavailable\n"), Err(Failure::Project));
        assert_eq!(endpoint("unsupported\n"), Err(Failure::Unsupported));
        assert_eq!(endpoint("exists\n"), Err(Failure::Exists));
        assert_eq!(endpoint("draft\n"), Err(Failure::Draft));
        assert_eq!(endpoint("busy\n"), Err(Failure::Busy));
        for invalid in [
            ROOT.replace("127.0.0.1", "localhost"),
            ROOT.replace("44123", "0"),
            ROOT.replace("127.", "name@127."),
            ROOT.replace("abc", ""),
            ROOT.replace("abc", "a/b"),
            ROOT.replace("abc", "x/../abc"),
            format!("{ROOT}#extra"),
            format!("{ROOT}?test"),
        ] {
            assert_eq!(endpoint(&invalid), Err(Failure::Service));
        }
    }

    #[test]
    fn only_editor_downloads_can_use_local_blobs() {
        let root = endpoint(ROOT).unwrap();
        assert!(!download(&root, &root, true));
        let export = Url::parse("blob:http://127.0.0.1:44123/resource").unwrap();
        let other = Url::parse("blob:http://127.0.0.1:40000/resource").unwrap();
        assert!(download(&root, &export, true));
        assert!(!download(&root, &export, false));
        assert!(!download(&root, &other, true));
        assert!(!allowed(&root, &export));
    }

    #[test]
    fn navigation_stays_in_the_current_project() {
        let root = endpoint(ROOT).unwrap();
        assert!(allowed(&root, &root));
        assert!(allowed(&root, &root.join("002/assembly.step").unwrap()));
        for path in [
            "https://example.org/",
            "file:///etc/hosts",
            "http://127.0.0.1:9999/",
            "../stale/",
            "latest/summary",
            "jobs/session",
            "1/model.py",
            "1/costs.csv?x",
        ] {
            assert!(!allowed(&root, &root.join(path).unwrap()));
        }
    }

    #[test]
    fn export_dialog_chooses_safe_filename_and_protects_project_files() {
        let root = endpoint(ROOT).unwrap();
        let step = root.join("002/assembly.step").unwrap();
        assert_eq!(
            export_filename(&step, Path::new("/tmp/assembly (1).step")),
            "assembly.step"
        );
        let blob = Url::parse("blob:http://127.0.0.1:44123/resource").unwrap();
        assert_eq!(
            export_filename(&blob, Path::new("/tmp/v002.zip")),
            "v002.zip"
        );
        assert_eq!(export_filename(&blob, Path::new("/")), "export");

        let base = std::env::temp_dir().join(format!("mango-export-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let project = base.join("project");
        let runs = project.join("runs/001");
        let outside = base.join("exports");
        std::fs::create_dir_all(&runs).unwrap();
        std::fs::create_dir_all(&outside).unwrap();
        let plan = project.join("plan.json");
        std::fs::write(&plan, "{}").unwrap();

        assert!(export_destination(&project, &project.join("v001.zip")).is_err());
        assert!(export_destination(&project, &runs.join("assembly.step")).is_err());
        assert!(export_destination(&plan, &runs.join("v001.html")).is_err());
        assert!(export_destination(&project, Path::new("relative.zip")).is_err());
        let ok = export_destination(&project, &outside.join("v001.zip")).unwrap();
        assert_eq!(ok.file_name().unwrap(), "v001.zip");
        assert!(export_destination(&plan, &outside.join("v001.html")).is_ok());

        let _ = std::fs::remove_dir_all(&base);
    }
}
