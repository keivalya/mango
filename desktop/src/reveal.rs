//! Native File menu action. No webview link or command can supply a path.
use crate::Host;
use same_file::Handle;
use std::{
    path::Path,
    process::{Command, Stdio},
};
use tauri::{menu::MenuItem, AppHandle, Manager, Wry};

struct Action(MenuItem<Wry>);

pub fn menu(app: &AppHandle) -> tauri::Result<MenuItem<Wry>> {
    let label = match std::env::consts::OS {
        "macos" => "Show in Finder",
        "windows" => "Show in File Explorer",
        _ => "Show in File Manager",
    };
    let item = MenuItem::with_id(app, "show-folder", label, false, None::<&str>)?;
    app.manage(Action(item.clone()));
    Ok(item)
}

pub fn refresh(app: &AppHandle) {
    let enabled = app
        .state::<Host>()
        .active
        .lock()
        .unwrap()
        .as_ref()
        .is_some_and(|s| s.directory.is_some());
    let _ = app.state::<Action>().0.set_enabled(enabled);
}

pub fn created(app: &AppHandle, root: &tauri::Url) {
    // A late acknowledgement must never enable reveal for the next composer.
    let host = app.state::<Host>();
    let mut active = host.active.lock().unwrap();
    let Some(session) = active.as_mut().filter(|s| &s.root == root) else {
        return;
    };
    session.bind_directory();
    drop(active);
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || refresh(&handle));
}

#[cfg(all(feature = "smoke", debug_assertions))]
pub fn enabled(app: &AppHandle) -> bool {
    app.state::<Action>().0.is_enabled().unwrap_or(false)
}

pub fn show(app: &AppHandle) {
    let host = app.state::<Host>();
    let Some((path, directory)) = host
        .active
        .lock()
        .unwrap()
        .as_ref()
        .and_then(|s| Some((s.project.clone(), s.directory.clone()?)))
    else {
        return;
    };
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    tauri::async_runtime::spawn(async move {
        let result =
            tauri::async_runtime::spawn_blocking(move || reveal(&path, &directory, file_manager()))
                .await;
        if !matches!(result, Ok(Ok(()))) {
            let reason = match result {
                Ok(Err(Problem::Missing)) => {
                    "The folder moved or is offline. Use File → Open Recent to find it."
                }
                _ => "Couldn’t open the file manager. Try again in a moment.",
            };
            rfd::AsyncMessageDialog::new()
                .set_parent(&window)
                .set_title("Mango")
                .set_description(reason)
                .show()
                .await;
        }
    });
}

#[cfg(target_os = "macos")]
fn file_manager() -> Command {
    let mut command = Command::new("/usr/bin/open");
    command.arg("-R");
    command
}

#[cfg(windows)]
fn file_manager() -> Command {
    let windows = std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into());
    let mut command = Command::new(Path::new(&windows).join("explorer.exe"));
    command.arg("/select,");
    command
}

#[cfg(not(any(windows, target_os = "macos")))]
fn file_manager() -> Command {
    Command::new("xdg-open")
}

#[derive(Debug, PartialEq)]
enum Problem {
    Missing,
    Launch,
}

fn reveal(path: &Path, original: &Handle, mut command: Command) -> Result<(), Problem> {
    // A renamed directory can be replaced by a link or a completely different folder.
    if !path.is_absolute()
        || !path.is_dir()
        || dunce::canonicalize(path).as_deref().ok() != Some(path)
        || Handle::from_path(path).as_ref().ok() != Some(original)
    {
        return Err(Problem::Missing);
    }
    let status = command
        .arg(path)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|_| Problem::Launch)?;
    // Explorer can return 1 after handing off to an existing window.
    if status.success() || (cfg!(windows) && status.code() == Some(1)) {
        Ok(())
    } else {
        Err(Problem::Launch)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn the_native_command_is_specific_to_the_file_manager() {
        let command = file_manager();
        let program = Path::new(command.get_program()).file_name().unwrap();
        let args: Vec<_> = command.get_args().collect();
        #[cfg(target_os = "macos")]
        assert!(program == "open" && args == ["-R"]);
        #[cfg(windows)]
        assert!(program == "explorer.exe" && args == ["/select,"]);
        #[cfg(target_os = "linux")]
        assert!(program == "xdg-open" && args.is_empty());
    }

    #[test]
    fn deleted_or_replaced_folders_cannot_launch_a_command() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&root).unwrap();
        let path = dunce::canonicalize(&root).unwrap().join("Scout");
        fs::create_dir(&path).unwrap();
        let original = Handle::from_path(&path).unwrap();
        let stub = || Command::new(root.join("missing-program"));
        assert_eq!(reveal(&path, &original, stub()), Err(Problem::Launch));
        let moved = root.join("Moved");
        fs::rename(&path, &moved).unwrap();
        assert_eq!(reveal(&path, &original, stub()), Err(Problem::Missing));
        fs::create_dir(&path).unwrap();
        assert_eq!(reveal(&path, &original, stub()), Err(Problem::Missing));
        #[cfg(unix)]
        {
            fs::remove_dir(&path).unwrap();
            std::os::unix::fs::symlink(&moved, &path).unwrap();
            assert_eq!(reveal(&path, &original, stub()), Err(Problem::Missing));
        }
        drop(original);
        fs::remove_dir_all(root).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn local_recorder_receives_exactly_one_literal_project_path() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&root).unwrap();
        let path = dunce::canonicalize(&root)
            .unwrap()
            .join("A & B's $(echo Éclair), Rover");
        fs::create_dir(&path).unwrap();
        let recorder = root.join("record");
        fs::write(
            &recorder,
            "test \"$#\" = 1 && printf '%s' \"$1\" > \"$RECORD\"\n",
        )
        .unwrap();
        let output = root.join("arguments");
        let mut command = Command::new("/bin/sh");
        command.arg(&recorder).env("RECORD", &output);
        reveal(&path, &Handle::from_path(&path).unwrap(), command).unwrap();
        assert_eq!(fs::read_to_string(output).unwrap(), path.to_str().unwrap());
        fs::remove_dir_all(root).unwrap();
    }
}
