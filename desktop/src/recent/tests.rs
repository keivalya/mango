use super::*;
use std::fs;

struct Profile(PathBuf);

impl Profile {
    fn new() -> Self {
        let path = std::env::temp_dir().join(Uuid::new_v4().to_string());
        fs::create_dir(&path).unwrap();
        Self(dunce::canonicalize(path).unwrap())
    }

    fn file(&self) -> PathBuf {
        self.0.join(".mango/desktop/recent-v1.json")
    }

    fn project(&self, name: &str) -> Project {
        let folder = self.0.join(name);
        fs::create_dir_all(folder.join("runs")).unwrap();
        fs::write(folder.join(".mango.json"), "{}").unwrap();
        fs::write(folder.join("plan.json"), "{}").unwrap();
        Project::opened(&folder, Mode::Review).unwrap()
    }

    fn draft(&self, project: &Project) -> PathBuf {
        self.0
            .join(".mango/desktop/drafts")
            .join(store::draft_key(&project.folder).unwrap())
            .join("request.txt")
    }
}

impl Drop for Profile {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn history_is_bounded_and_the_latest_mode_wins_across_restarts() {
    let profile = Profile::new();
    let store = Store::new(&profile.0);
    for i in 0..7 {
        store.remember(profile.project(&i.to_string())).unwrap();
    }
    let saved = store.list();
    assert_eq!(saved.len(), 6);
    assert_eq!(name(&saved[5].folder), "1");
    let folder = &saved[4].folder;
    for (file, mode) in [(".mango.json", Mode::Edit), ("plan.json", Mode::Review)] {
        let project = Project::opened(&folder.join(file), mode).unwrap();
        store.remember(project.clone()).unwrap();
        let reopened = Store::new(&profile.0).list();
        assert_eq!(reopened[0], project);
        assert_eq!(reopened.iter().filter(|p| p.folder == *folder).count(), 1);
        assert_eq!(reopened[1], saved[0]);
    }
    fs::remove_dir(folder.join("runs")).unwrap();
    assert_eq!(store.list()[0], saved[0]);
}

#[test]
fn only_a_saved_draft_can_restore_a_missing_destination() {
    let profile = Profile::new();
    let store = Store::new(&profile.0);
    let draft = Project::opened(&profile.0.join("Unsent Éclair"), Mode::Create).unwrap();
    assert!(store.remember(draft.clone()).unwrap().is_empty());
    assert!(!profile.file().exists());
    let path = profile.draft(&draft);
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(&path, "private request").unwrap();
    store.remember(draft.clone()).unwrap();
    assert_eq!(store.list(), vec![draft.clone()]);
    let json: serde_json::Value =
        serde_json::from_slice(&fs::read(profile.file()).unwrap()).unwrap();
    assert_eq!(
        json,
        serde_json::json!([{"folder": draft.folder, "mode": "create"}])
    );
    assert!(!draft.folder.exists());
    for invalid in ["".to_owned(), "x".repeat(12001)] {
        fs::write(&path, invalid).unwrap();
        assert!(store.list().is_empty());
    }
    fs::write(&path, "private request").unwrap();
    // A different process can take this name while Mango is closed.
    profile.project("Unsent Éclair");
    assert!(store.list().is_empty());
    assert!(store.has_history());
    store.clear().unwrap();
    assert!(!profile.file().exists());
    assert_eq!(fs::read_to_string(path).unwrap(), "private request");
    assert!(draft.folder.join(".mango.json").is_file());
}

#[test]
fn only_the_session_that_created_the_checkpoint_reopens_for_editing() {
    let profile = Profile::new();
    let store = Store::new(&profile.0);
    let blank = Project::opened(&profile.0.join("Rover"), Mode::Create).unwrap();
    let project = profile.project("Rover");
    let owner = home().join("first").unwrap();
    let mut pending = (owner.clone(), blank);
    acknowledge(Some(&mut pending), &home().join("second").unwrap());
    assert!(store.remember(pending.1.clone()).unwrap().is_empty());
    acknowledge(Some(&mut pending), &owner);
    store.remember(pending.1).unwrap();
    assert_eq!(
        store.list(),
        vec![Project {
            mode: Mode::Edit,
            ..project
        }]
    );
}

#[test]
fn history_survives_writer_contention_and_ignores_invalid_data() {
    let profile = Profile::new();
    let store = Store::new(&profile.0);
    let original = profile.project("Original");
    store.remember(original.clone()).unwrap();
    let lock = fs::OpenOptions::new()
        .write(true)
        .open(profile.file().with_file_name("recent.lock"))
        .unwrap();
    lock.try_lock().unwrap();
    assert!(store.remember(profile.project("Other")).is_err());
    assert!(store.clear().is_err());
    assert_eq!(store.list(), vec![original.clone()]);
    drop(lock);
    let mut data = serde_json::json!([original]);
    data[0]["token"] = serde_json::json!("ignored");
    for bytes in [
        serde_json::to_vec(&data).unwrap(),
        vec![b'{'],
        vec![0; 131073],
    ] {
        fs::write(profile.file(), bytes).unwrap();
        assert!(store.list().is_empty());
    }
    store.remember(original.clone()).unwrap();
    assert_eq!(store.list(), vec![original]);
}

#[test]
fn launcher_accepts_only_the_current_first_link_on_the_bundled_origin() {
    let profile = Profile::new();
    let projects = vec![profile.project("Desk/Scout"), profile.project("Lab/Scout")];
    let items = entries(projects.clone());
    assert_eq!(items[0].name, "Scout · Desk");
    assert_eq!(items[1].name, "Scout · Lab");
    assert_eq!(name(Path::new("A\nB\u{202e}C")), "A B C");
    let url = home().join(&items[0].id).unwrap();
    assert_eq!(launcher_id(&items, &url), Some(items[0].id.clone()));
    assert_eq!(
        launcher_id(&items, &home().join(&items[1].id).unwrap()),
        None
    );
    assert_eq!(
        launcher_id(&items, &url.join("?path=elsewhere").unwrap()),
        None
    );
    let other = Url::parse("http://127.0.0.1:4321/")
        .unwrap()
        .join(&items[0].id)
        .unwrap();
    assert_eq!(launcher_id(&items, &other), None);
    assert_eq!(launcher_id(&entries(projects), &url), None);
    assert_eq!(launcher_id(&[], &url), None);
}

#[cfg(unix)]
#[test]
fn private_history_does_not_follow_redirected_projects_or_profile_links() {
    use std::os::unix::fs::{symlink, PermissionsExt};
    let profile = Profile::new();
    let store = Store::new(&profile.0);
    let first = profile.project("First");
    let other = profile.project("Other");
    store.remember(first.clone()).unwrap();
    assert_eq!(
        fs::metadata(profile.file()).unwrap().permissions().mode() & 0o777,
        0o600
    );
    fs::rename(&first.folder, profile.0.join("Moved")).unwrap();
    symlink(&other.folder, first.folder).unwrap();
    assert!(store.list().is_empty());
    let target = profile.0.join("target");
    fs::rename(profile.file(), &target).unwrap();
    symlink(&target, profile.file()).unwrap();
    assert!(store.remember(other.clone()).is_err());
    let second = Profile::new();
    symlink(profile.0.join(".mango"), second.0.join(".mango")).unwrap();
    assert!(Store::new(&second.0).remember(other).is_err());
    assert!(target.is_file());
}
