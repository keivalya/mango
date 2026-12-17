//! Only native actions can choose a directory. A recovered shortcut retains its access mode.
use crate::{
    recent::{self, Project},
    session::{DraftCopy, Mode},
};
use rfd::{AsyncFileDialog, AsyncMessageDialog, MessageButtons, MessageDialogResult};
use std::path::PathBuf;
use tauri::{Manager, WebviewWindow};

pub enum Selection {
    Folder,
    File,
    Edit,
    Create,
    Path(PathBuf, Mode),
    Locate(Project),
}

pub struct Choice {
    pub path: PathBuf,
    pub mode: Mode,
    pub previous_location: Option<Project>,
    pub draft: Option<DraftCopy>,
}

impl Choice {
    fn open(path: PathBuf, mode: Mode) -> Self {
        Self {
            path,
            mode,
            previous_location: None,
            draft: None,
        }
    }
}

impl Selection {
    pub async fn choose(self, window: &WebviewWindow) -> Option<Choice> {
        let dialog = || AsyncFileDialog::new().set_parent(window);
        let (picked, mode) = match self {
            Self::Path(path, mode) => {
                return Some(Choice::open(std::path::absolute(path).ok()?, mode));
            }
            Self::Create => (
                dialog()
                    .set_title("Choose where to create the new Mango project")
                    .set_file_name("new-robot")
                    .save_file()
                    .await,
                Mode::Create,
            ),
            Self::Folder => (
                dialog()
                    .set_title("Open a Mango project folder")
                    .pick_folder()
                    .await,
                Mode::Review,
            ),
            Self::Edit => (
                dialog()
                    .set_title("Edit a Mango project")
                    .pick_folder()
                    .await,
                Mode::Edit,
            ),
            Self::File => (
                dialog()
                    .set_title("Choose the project's plan.json")
                    .add_filter("Project", &["json"])
                    .pick_file()
                    .await,
                Mode::Review,
            ),
            Self::Locate(old) => return locate(window, old).await,
        };
        Some(Choice::open(picked?.path().to_owned(), mode))
    }
}

async fn pick_folder(window: &WebviewWindow, title: String) -> Option<PathBuf> {
    #[cfg(all(feature = "smoke", debug_assertions))]
    if let Some(test) = window.try_state::<crate::smoke::Recovery>() {
        return Some(test.folder.clone());
    }
    AsyncFileDialog::new()
        .set_parent(window)
        .set_title(title)
        .pick_folder()
        .await
        .map(|file| file.path().to_owned())
}

const COPY: &str = "Copy Draft";
const SKIP: &str = "Open Without Copying";

fn copy_decision(answer: MessageDialogResult) -> Option<bool> {
    match answer {
        MessageDialogResult::Yes => Some(true),
        MessageDialogResult::No => Some(false),
        MessageDialogResult::Custom(label) if label == COPY => Some(true),
        MessageDialogResult::Custom(label) if label == SKIP => Some(false),
        _ => None,
    }
}

async fn confirm_copy(window: &WebviewWindow, from: &Project, to: &Project) -> Option<bool> {
    #[cfg(all(feature = "smoke", debug_assertions))]
    if let Some(test) = window.try_state::<crate::smoke::Recovery>() {
        return Some(test.copy);
    }
    let label = |project: &Project| {
        let folder = &project.folder;
        let name = recent::name(folder);
        if from.folder.file_name() == to.folder.file_name() {
            if let Some(parent) = folder.parent() {
                return format!("{} / {name}", recent::name(parent));
            }
        }
        name
    };
    let question = format!(
        "Copy the unsent draft from “{}” to “{}”? The original will stay where it is.",
        label(from),
        label(to)
    );
    let answer = AsyncMessageDialog::new()
        .set_parent(window)
        .set_title("Mango")
        .set_description(question)
        .set_buttons(MessageButtons::YesNoCancelCustom(
            COPY.into(),
            SKIP.into(),
            "Cancel".into(),
        ))
        .show()
        .await;
    copy_decision(answer)
}

async fn locate(window: &WebviewWindow, old: Project) -> Option<Choice> {
    let action = match old.mode {
        Mode::Review => "review",
        Mode::Edit => "edit",
        Mode::Create => return None,
    };
    let name = recent::name(&old.folder);
    let path = pick_folder(
        window,
        format!("Choose the new folder for “{name}” to {action}"),
    )
    .await?;
    let Ok((target, offered)) = recent::replacement(window.app_handle(), &old, &path) else {
        AsyncMessageDialog::new()
            .set_parent(window)
            .set_title("Mango")
            .set_description(format!("Choose a saved Mango project to {action}."))
            .show()
            .await;
        return None;
    };
    let mut draft = None;
    if let Some(copy) = offered {
        // Do not send a draft to a different directory swapped in during the prompt.
        let selected = same_file::Handle::from_path(&target.folder).ok()?;
        if confirm_copy(window, &old, &target).await? {
            draft = Some(copy);
        }
        if target.needs_picker() || same_file::Handle::from_path(&target.folder).ok()? != selected {
            return None;
        }
    }
    Some(Choice {
        path: target.folder,
        mode: old.mode,
        previous_location: Some(old),
        draft,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_explicit_consent_copies_a_draft_and_dismissal_cancels_recovery() {
        assert_eq!(copy_decision(MessageDialogResult::Yes), Some(true));
        assert_eq!(
            copy_decision(MessageDialogResult::Custom(COPY.into())),
            Some(true)
        );
        assert_eq!(copy_decision(MessageDialogResult::No), Some(false));
        assert_eq!(
            copy_decision(MessageDialogResult::Custom(SKIP.into())),
            Some(false)
        );
        assert_eq!(copy_decision(MessageDialogResult::Cancel), None);
        assert_eq!(
            copy_decision(MessageDialogResult::Custom("Cancel".into())),
            None
        );
        assert_eq!(copy_decision(MessageDialogResult::Ok), None);
    }
}
