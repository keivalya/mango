#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod exports;
mod recent;
mod session;
#[cfg(all(feature = "smoke", debug_assertions))]
mod smoke;

use session::{Failure, Mode, Session};
use std::{
    io::Read,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
};
use tauri::{
    menu::{Menu, MenuItem, SubmenuBuilder},
    webview::NewWindowResponse,
    AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Wry,
};

#[derive(Default)]
struct Host {
    active: Mutex<Option<Session>>,
    opening: AtomicBool,
    exports: Mutex<exports::Pending>,
}

enum Selection {
    Folder,
    File,
    Edit,
    Create,
    Path(PathBuf, Mode),
}

fn home() -> Url {
    // Tauri serves bundled pages on a distinct local origin on Windows.
    if cfg!(windows) {
        "http://tauri.localhost/"
    } else {
        "tauri://localhost/"
    }
    .parse()
    .unwrap()
}

fn runtime(app: &AppHandle) -> Result<PathBuf, Failure> {
    let executable = if cfg!(windows) {
        "python.exe"
    } else {
        "bin/python3"
    };
    let bundled = app
        .path()
        .resource_dir()
        .map_err(|_| Failure::Service)?
        .join("runtime")
        .join(executable);
    #[cfg(debug_assertions)]
    if !bundled.is_file() {
        let bin = if cfg!(windows) {
            "Scripts/python.exe"
        } else {
            "bin/python"
        };
        return Ok(PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../.venv")
            .join(bin));
    }
    Ok(bundled)
}

fn message(window: &WebviewWindow, reason: Failure) {
    let description = match reason {
        Failure::Project => {
            "Choose a Mango project folder with a saved build, or select its plan.json file."
        }
        Failure::Unsupported => {
            "Choose a saved Mango design or a paused request. Custom models open for review only."
        }
        Failure::Exists => "That folder already exists. Choose a new folder name.",
        Failure::Busy => "This project is being updated. Wait for it to finish, then try again.",
        Failure::Service => "Studio stopped. Reopen the project to continue from its last save.",
    };
    rfd::MessageDialog::new()
        .set_parent(window)
        .set_title("Mango")
        .set_description(description)
        .show();
}

fn install(window: &WebviewWindow, next: Session) -> Result<(), Failure> {
    let host = window.state::<Host>();
    let root = next.root.clone();
    let project = next.project.clone();
    let mode = next.mode;
    // Pin navigation before the first request. Never hold the lock across a webview call.
    let previous = host.active.lock().unwrap().replace(next);
    if window.navigate(root.clone()).is_err() {
        *host.active.lock().unwrap() = previous;
        return Err(Failure::Service);
    }
    drop(previous);
    recent::opened(window.app_handle(), &project, mode, root);
    Ok(())
}

fn lost(app: &AppHandle, root: Url) {
    let host = app.state::<Host>();
    let mut active = host.active.lock().unwrap();
    // A previous child can exit after a replacement has already reached Studio.
    if active.as_ref().is_none_or(|session| session.root != root) {
        return;
    }
    let closed = active.take();
    drop(active);
    drop(closed);
    recent::closed(app, true);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.set_title("Mango");
        let _ = window.navigate(home());
        message(&window, Failure::Service);
    }
}

fn open(app: &AppHandle, selection: Selection) {
    if app.state::<Host>().opening.swap(true, Ordering::AcqRel) {
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let Some(window) = app.get_webview_window("main") else {
            return;
        };
        let mode = match &selection {
            Selection::Create => Mode::Create,
            Selection::Edit => Mode::Edit,
            Selection::Folder | Selection::File => Mode::Review,
            Selection::Path(_, mode) => *mode,
        };
        let path = match selection {
            Selection::Path(path, _) => std::path::absolute(&path).ok(),
            Selection::Create => rfd::AsyncFileDialog::new()
                .set_parent(&window)
                .set_title("Choose where to create the new Mango project")
                .set_file_name("new-robot")
                .save_file()
                .await
                .map(|f| f.path().to_owned()),
            Selection::Folder | Selection::Edit => rfd::AsyncFileDialog::new()
                .set_parent(&window)
                .set_title(if mode == Mode::Edit {
                    "Edit a Mango project"
                } else {
                    "Open a Mango project folder"
                })
                .pick_folder()
                .await
                .map(|f| f.path().to_owned()),
            Selection::File => rfd::AsyncFileDialog::new()
                .set_parent(&window)
                .set_title("Choose the project's plan.json")
                .add_filter("Project", &["json"])
                .pick_file()
                .await
                .map(|f| f.path().to_owned()),
        };
        let Some(path) = path else {
            app.state::<Host>().opening.store(false, Ordering::Release);
            return;
        };
        let _ = window.set_title(if mode == Mode::Create {
            "Preparing workspace…"
        } else {
            "Opening project…"
        });
        let python = runtime(&app);
        let started =
            tauri::async_runtime::spawn_blocking(move || Session::open(&python?, &path, mode))
                .await
                .unwrap_or(Err(Failure::Service));
        let _ = app.run_on_main_thread(move || {
            let host = window.state::<Host>();
            let opened = started.and_then(|(session, mut output)| {
                let root = session.root.clone();
                install(&window, session)?;
                let app = window.app_handle().clone();
                // Only a new design can acknowledge creation before EOF.
                thread::spawn(move || {
                    let mut byte = [0];
                    if output.read_exact(&mut byte).is_ok() && mode == Mode::Create && byte == *b"+"
                    {
                        recent::created(&app, &root);
                        let _ = output.read(&mut byte);
                    }
                    let handle = app.clone();
                    let _ = app.run_on_main_thread(move || lost(&handle, root));
                });
                Ok(())
            });
            let title = match host.active.lock().unwrap().as_ref() {
                Some(s) if s.mode == Mode::Create => "Mango Studio — New Design",
                Some(s) if s.mode == Mode::Edit => "Mango Studio — Editing",
                Some(_) => "Mango Studio — Review",
                None => "Mango",
            };
            let _ = window.set_title(title);
            if let Err(reason) = opened {
                message(&window, reason);
            }
            host.opening.store(false, Ordering::Release);
        });
    });
}

fn navigate(app: &AppHandle, target: &Url) -> bool {
    let host = app.state::<Host>();
    if let Some(session) = host.active.lock().unwrap().as_ref() {
        return session::allowed(&session.root, target);
    }
    // Only the bundled start screen can request a picker. It cannot supply a path.
    let base = home();
    if recent::is_launcher(target) {
        return true;
    }
    if target == &base.join("new-project").unwrap() {
        open(app, Selection::Create);
    } else if target == &base.join("open-folder").unwrap() {
        open(app, Selection::Folder);
    } else if target == &base.join("open-file").unwrap() {
        open(app, Selection::File);
    } else if target == &base.join("edit-project").unwrap() {
        open(app, Selection::Edit);
    } else {
        recent::navigate(app, target);
    }
    false
}

fn menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let create = MenuItem::with_id(app, "new-project", "New Design…", true, Some("CmdOrCtrl+N"))?;
    let folder = MenuItem::with_id(
        app,
        "folder",
        "Open Project Folder…",
        true,
        Some("CmdOrCtrl+O"),
    )?;
    let file = MenuItem::with_id(
        app,
        "file",
        "Open Project File…",
        true,
        Some("CmdOrCtrl+Shift+O"),
    )?;
    let manage = MenuItem::with_id(
        app,
        "edit-project",
        "Edit Project",
        true,
        Some("CmdOrCtrl+E"),
    )?;
    let recent = recent::menu(app)?;
    let projects = SubmenuBuilder::new(app, "File")
        .items(&[&create, &folder, &file, &manage, &recent])
        .separator()
        .close_window();
    #[cfg(not(target_os = "macos"))]
    let projects = projects.quit();
    let projects = projects.build()?;
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;
    let window = SubmenuBuilder::new(app, "Window")
        .minimize()
        .fullscreen()
        .build()?;
    #[cfg(target_os = "macos")]
    let mango = SubmenuBuilder::new(app, "Mango")
        .hide()
        .hide_others()
        .separator()
        .quit()
        .build()?;
    Menu::with_items(
        app,
        &[
            #[cfg(target_os = "macos")]
            &mango,
            &projects,
            &edit,
            &window,
        ],
    )
}

fn main() {
    if matches!(std::env::args().nth(1).as_deref(), Some("--version" | "-V")) {
        println!("mango-desktop {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    #[cfg(not(debug_assertions))]
    std::panic::set_hook(Box::new(|_| {
        eprintln!("Mango stopped unexpectedly.");
    }));
    let app = tauri::Builder::default()
        .manage(Host::default())
        .menu(menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "new-project" => open(app, Selection::Create),
            "folder" => open(app, Selection::Folder),
            "file" => open(app, Selection::File),
            id if id == "clear-recent" || id.starts_with("recent-") => recent::select(app, id),
            "edit-project" => {
                let host = app.state::<Host>();
                let selection = match host.active.lock().unwrap().as_ref() {
                    Some(s) if s.mode == Mode::Review => {
                        Selection::Path(s.project.clone(), Mode::Edit)
                    }
                    _ => Selection::Edit,
                };
                open(app, selection);
            }
            _ => {}
        })
        .setup(|app| {
            let handle = app.handle().clone();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Mango")
                .inner_size(1120., 700.)
                .min_inner_size(620., 460.)
                .center()
                .incognito(true)
                .devtools(false)
                .disable_drag_drop_handler()
                .on_page_load(|window, page| {
                    if matches!(page.event(), tauri::webview::PageLoadEvent::Finished)
                        && recent::is_launcher(page.url())
                    {
                        recent::launcher(&window);
                    }
                })
                .on_navigation(move |url| navigate(&handle, url))
                .on_new_window(|_, _| NewWindowResponse::Deny)
                .on_download(exports::handle)
                .build()?
                .set_focus()?;
            #[cfg(all(feature = "smoke", debug_assertions))]
            smoke::start(app.handle().clone());
            #[cfg(not(all(feature = "smoke", debug_assertions)))]
            {
                let mut args = std::env::args_os().skip(1);
                if let Some(first) = args.next() {
                    if first == "--edit" {
                        open(
                            app.handle(),
                            args.next()
                                .map_or(Selection::Edit, |p| Selection::Path(p.into(), Mode::Edit)),
                        );
                    } else if first == "--new" {
                        open(
                            app.handle(),
                            args.next().map_or(Selection::Create, |p| {
                                Selection::Path(p.into(), Mode::Create)
                            }),
                        );
                    } else {
                        open(app.handle(), Selection::Path(first.into(), Mode::Review));
                    }
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Could not initialize Mango");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            let host = app.state::<Host>();
            let active = host.active.lock().unwrap().take();
            drop(active);
            recent::closed(app, false);
            host.exports.lock().unwrap().clear();
        }
    });
}
