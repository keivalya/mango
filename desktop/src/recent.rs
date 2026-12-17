//! Recent projects belong to the native host. The launcher gets one label and an opaque link.
mod store;
#[cfg(test)]
mod tests;

use crate::{
    home, open,
    session::{DraftCopy, Failure, Mode},
    Host, Selection,
};
use std::{
    path::{Path, PathBuf},
    sync::Mutex,
};
pub use store::Project;
use store::Store;
use tauri::{
    menu::{MenuItem, PredefinedMenuItem, Submenu},
    AppHandle, Manager, Url, WebviewWindow, Wry,
};
use uuid::Uuid;

struct Item {
    id: String,
    project: Project,
    name: String,
    missing: bool,
}

struct History {
    store: Store,
    menu: Submenu<Wry>,
    items: Mutex<Vec<Item>>,
    creating: Mutex<Option<(Url, Project)>>,
}

pub fn name(path: &Path) -> String {
    path.file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .chars()
        .map(|c| {
            if c.is_control() || matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}') {
                ' '
            } else {
                c
            }
        })
        .collect()
}

fn entries(projects: Vec<Project>) -> Vec<Item> {
    let names: Vec<_> = projects.iter().map(|p| name(&p.folder)).collect();
    let mut items: Vec<_> = projects
        .into_iter()
        .enumerate()
        .map(|(i, project)| {
            let mut label = names[i].clone();
            if names.iter().filter(|n| **n == label).count() > 1 {
                if let Some(parent) = project.folder.parent().filter(|p| p.file_name().is_some()) {
                    label.push_str(" · ");
                    label.push_str(&name(parent));
                }
            }
            Item {
                id: format!("recent-{}", Uuid::new_v4()),
                missing: project.needs_picker(),
                project,
                name: label,
            }
        })
        .collect();
    // Offer a usable project first. If every volume is offline, offer to find one.
    items.sort_by_key(|item| item.missing);
    items
}

impl History {
    fn update(&self, app: &AppHandle, projects: Vec<Project>) -> tauri::Result<()> {
        let items = entries(projects);
        for previous in self.menu.items()? {
            self.menu.remove(&previous)?;
        }
        for item in &items {
            let mode = match item.project.mode {
                Mode::Create => "Draft",
                Mode::Edit => "Edit",
                Mode::Review => "Review",
            };
            let name = item.name.replace('&', "&&");
            let title = if item.missing {
                format!("Find {name}… — {mode}")
            } else {
                format!("{name} — {mode}")
            };
            self.menu.append(&MenuItem::with_id(
                app,
                &item.id,
                title,
                true,
                None::<&str>,
            )?)?;
        }
        if !items.is_empty() {
            self.menu.append(&PredefinedMenuItem::separator(app)?)?;
        }
        // Hidden drafts and malformed history can still be cleared.
        let can_clear = !items.is_empty() || self.store.has_history();
        self.menu.append(&MenuItem::with_id(
            app,
            "clear-recent",
            "Clear Recent",
            can_clear,
            None::<&str>,
        )?)?;
        self.menu.set_enabled(can_clear)?;
        *self.items.lock().unwrap() = items;
        Ok(())
    }

    fn finish_creation(&self) {
        if let Some((_, project)) = self.creating.lock().unwrap().take() {
            let _ = self.store.remember(project);
        }
    }
}

pub fn menu(app: &AppHandle) -> tauri::Result<Submenu<Wry>> {
    let menu = Submenu::new(app, "Open Recent", false)?;
    // Match Python's Path.home(), including disposable profiles for offline checks.
    let variable = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    let home = std::env::var_os(variable)
        .map(PathBuf::from)
        .or_else(|| app.path().home_dir().ok());
    if let Some(home) = home.filter(|p| p.is_absolute()) {
        let history = History {
            store: Store::new(&home),
            menu: menu.clone(),
            items: Mutex::default(),
            creating: Mutex::default(),
        };
        history.update(app, history.store.list())?;
        app.manage(history);
    }
    Ok(menu)
}

pub fn opened(app: &AppHandle, path: &Path, mode: Mode, root: Url, previous: Option<&Project>) {
    let Some(history) = app.try_state::<History>() else {
        return;
    };
    history.finish_creation();
    // Session startup already resolved the picker selection to its project root.
    let project = Project {
        folder: path.to_owned(),
        mode,
    };
    // The blank composer owns no folder. Check for saved work when it closes.
    if mode == Mode::Create {
        *history.creating.lock().unwrap() = Some((root, project));
        let _ = history.update(app, history.store.list());
    } else if let Ok(projects) = history.store.record(project, previous) {
        let _ = history.update(app, projects);
    }
}

// Another window could have reserved the same destination. Only the service that
// accepted the request can change its own draft into an editor.
pub fn created(app: &AppHandle, root: &Url) {
    if let Some(history) = app.try_state::<History>() {
        acknowledge(history.creating.lock().unwrap().as_mut(), root);
    }
}

fn acknowledge(pending: Option<&mut (Url, Project)>, root: &Url) {
    if let Some((_, project)) = pending.filter(|(owner, _)| owner == root) {
        project.mode = Mode::Edit;
    }
}

pub fn closed(app: &AppHandle, refresh: bool) {
    if let Some(history) = app.try_state::<History>() {
        history.finish_creation();
        if refresh {
            let _ = history.update(app, history.store.list());
        }
    }
}

pub fn is_launcher(url: &Url) -> bool {
    let base = home();
    url == &base || url == &base.join("index.html").unwrap()
}

pub fn launcher(window: &WebviewWindow) {
    let Some(history) = window.try_state::<History>() else {
        return;
    };
    let (text, link) = history
        .items
        .lock()
        .unwrap()
        .first()
        .map(|item| {
            let verb = if item.missing {
                "Find"
            } else if item.project.mode == Mode::Review {
                "Review"
            } else {
                "Continue"
            };
            let suffix = if item.missing { "…" } else { "" };
            (
                format!("{verb} {}{suffix}", item.name),
                format!("/{}", item.id),
            )
        })
        .unwrap_or_default();
    // Recheck the origin in the document in case a navigation won the race.
    let args = serde_json::json!([home().as_str(), text, link]);
    let _ = window.eval(format!(
        r#"(() => {{
        const [base, label, path] = {args};
        if (location.href !== base && location.href !== base + 'index.html') return;
        const a = document.getElementById('continue');
        if (!a) return;
        a.title = a.textContent = label;
        a.hidden = !path;
        if (path) a.setAttribute('href', path); else a.removeAttribute('href');
        if (path && document.activeElement === document.querySelector('[autofocus]')) a.focus();
    }})()"#
    ));
}

pub fn navigate(app: &AppHandle, target: &Url) {
    let Some(history) = app.try_state::<History>() else {
        return;
    };
    let latest = launcher_id(&history.items.lock().unwrap(), target);
    if let Some(id) = latest {
        select(app, &id);
    }
}

fn launcher_id(items: &[Item], target: &Url) -> Option<String> {
    let id = &items.first()?.id;
    (home().join(id).ok()? == *target).then(|| id.clone())
}

pub fn select(app: &AppHandle, id: &str) {
    let Some(history) = app.try_state::<History>() else {
        return;
    };
    let problem = if id == "clear-recent" {
        match history.store.clear() {
            Ok(()) => {
                history.creating.lock().unwrap().take();
                None
            }
            Err(_) => Some("Couldn’t clear recent projects. Try again in a moment."),
        }
    } else {
        let project = history
            .items
            .lock()
            .unwrap()
            .iter()
            .find(|item| item.id == id)
            .map(|item| item.project.clone());
        let Some(project) = project else { return };
        if history.store.list().contains(&project) {
            let selection = if project.needs_picker() {
                Selection::Locate(project)
            } else {
                Selection::Path(project.folder, project.mode)
            };
            open(app, selection);
            return;
        }
        Some("This item is no longer available in Open Recent.")
    };
    let _ = history.update(app, history.store.list());
    if let Some(window) = app.get_webview_window("main") {
        if app.state::<Host>().active.lock().unwrap().is_none() {
            launcher(&window);
        }
        if let Some(problem) = problem {
            rfd::MessageDialog::new()
                .set_parent(&window)
                .set_title("Mango")
                .set_description(problem)
                .show();
        }
    }
}

pub fn replacement(
    app: &AppHandle,
    previous: &Project,
    path: &Path,
) -> Result<(Project, Option<DraftCopy>), Failure> {
    let history = app.try_state::<History>().ok_or(Failure::Project)?;
    if previous.mode == Mode::Create
        || !history.store.list().contains(previous)
        || !path.is_dir()
        || path.is_symlink()
    {
        return Err(Failure::Project);
    }
    let target = Project::opened(path, previous.mode)
        .filter(|p| !p.needs_picker())
        .ok_or(Failure::Project)?;
    let draft = history.store.draft_copy(previous, &target.folder);
    Ok((target, draft))
}
