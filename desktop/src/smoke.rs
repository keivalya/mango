//! Opt-in native smoke test. Compiled only in debug builds with the smoke feature.
mod displays;

use super::{open, AppHandle, Host, Manager, Mode, Selection, WebviewWindow};
use std::{
    net::TcpStream,
    path::PathBuf,
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

pub struct Recovery {
    pub folder: PathBuf,
    pub copy: bool,
}

fn evaluate(window: &WebviewWindow, script: &str) -> Result<String, &'static str> {
    let (send, receive) = mpsc::channel();
    window
        .eval_with_callback(script, move |value| {
            let _ = send.send(value);
        })
        .map_err(|_| "Could not query Studio")?;
    receive
        .recv_timeout(Duration::from_secs(3))
        .map_err(|_| "Webview did not respond")
}

fn wait_for(
    window: &WebviewWindow,
    condition: &str,
    problem: &'static str,
) -> Result<(), &'static str> {
    // Initial or replacement navigation can discard a callback from the previous document.
    let deadline = Instant::now() + Duration::from_secs(12);
    while Instant::now() < deadline {
        if evaluate(window, condition).as_deref() == Ok("true") {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(100));
    }
    Err(problem)
}

fn run(app: &AppHandle) -> Result<(), &'static str> {
    let window = app.get_webview_window("main").ok_or("Missing window")?;
    let mut projects = std::env::args_os().skip(1);
    if projects.len() == 0 {
        return Err("Pass a project folder or plan.json");
    }
    wait_for(
        &window,
        "!!document.querySelector('main a[href=\"/edit-project\"]')",
        "Missing project picker",
    )?;
    println!("Launcher loaded");
    let mut previous = None;
    let mut mode = Mode::Review;
    let mut display_check = None;
    if crate::reveal::enabled(app) {
        return Err("Launcher can reveal an unopened project");
    }
    while let Some(path) = projects.next() {
        if path == "--displays" || path == "--resize" {
            // Display evidence must never use the debug host's checkout fallback.
            let python = super::runtime(app).map_err(|_| "Missing display runtime")?;
            if !python.is_file()
                || !python.starts_with(app.path().resource_dir().map_err(|_| "Missing resources")?)
            {
                return Err("Display checks require the packaged runtime");
            }
            display_check = Some(path == "--resize");
            continue;
        }
        if path == "--edit" {
            mode = Mode::Edit;
            continue;
        }
        if path == "--new" {
            mode = Mode::Create;
            continue;
        }
        let recover = path == "--recover" || path == "--recover-copy";
        if recover {
            let folder = projects.next().ok_or("Pass the relocated folder")?.into();
            app.manage(Recovery {
                folder,
                copy: path == "--recover-copy",
            });
            wait_for(
                &window,
                "document.querySelector('#continue')?.textContent.startsWith('Find ')",
                "Missing recovery link",
            )?;
        }
        let resume = path == "--continue" || recover;
        if resume {
            wait_for(
                &window,
                r#"!!document.querySelector('main #continue[href^="/recent-"]:not([hidden])') &&
                    [...document.querySelectorAll('main a')].filter(a => a.getClientRects().length).length === 4"#,
                "Missing recent project or unexpected launcher actions",
            )?;
            window
                .eval("document.getElementById('continue').click()")
                .map_err(|_| "Could not select the recent project")?;
        } else {
            open(app, Selection::Path(path.into(), mode));
        }
        for _ in 0..200 {
            let host = app.state::<Host>();
            if !host.opening.load(std::sync::atomic::Ordering::Acquire)
                && (!resume || host.active.lock().unwrap().is_some())
            {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        let port = app
            .state::<Host>()
            .active
            .lock()
            .unwrap()
            .as_ref()
            .filter(|s| s.mode == mode)
            .and_then(|s| s.root.port())
            .ok_or("Missing service or wrong access mode")?;
        if let Some(old) = previous {
            if TcpStream::connect(("127.0.0.1", old)).is_ok() {
                return Err("Previous service still running");
            }
        }
        previous = Some(port);
        if crate::reveal::enabled(app) != (mode != Mode::Create) {
            return Err("Incorrect folder reveal state");
        }
        if recover {
            let request = app.state::<Recovery>();
            let target = dunce::canonicalize(&request.folder).map_err(|_| "Missing target")?;
            if app
                .state::<Host>()
                .active
                .lock()
                .unwrap()
                .as_ref()
                .is_none_or(|s| s.project != target)
            {
                return Err("Opened a different project");
            }
            if request.copy {
                wait_for(
                    &window,
                    "!!document.querySelector('textarea')?.value",
                    "Missing copied draft",
                )?;
            }
            println!("Verified moved project");
        }
        if mode == Mode::Create {
            wait_for(
                &window,
                &format!(
                    "location.port === '{port}' &&
                document.documentElement.dataset.workspace === 'design' &&
                !!document.querySelector('#design textarea')"
                ),
                "Composer unavailable",
            )?;
            if resume {
                wait_for(
                    &window,
                    "!!document.querySelector('#design textarea')?.value",
                    "Missing saved draft",
                )?;
                println!("Verified restored draft");
            } else {
                println!("Verified blank desktop composer");
            }
            continue;
        }
        wait_for(
            &window,
            &format!(
                "location.port === '{port}' &&
            document.querySelector('article > canvas')?.style.visibility === 'visible' &&
            !!document.querySelector('[data-action=review]')"
            ),
            "Model unavailable",
        )?;
        if mode == Mode::Edit {
            wait_for(
                &window,
                "['design', 'doodle'].includes(document.documentElement.dataset.workspace)",
                "Editing unavailable",
            )?;
        }
        if let Some(resize_only) = display_check.take() {
            displays::run(&window, resize_only)?;
            continue;
        }
        if evaluate(&window, "document.hidden")? == "true" {
            // macOS suspends animation frames behind the lock screen. Still exercise the real controls.
            let focus = evaluate(
                &window,
                r#"(() => {
                const review = document.querySelector('[data-action=review]');
                review.focus();
                review.click();
                if (!document.querySelector('#panel').contains(document.activeElement)) return false;
                document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
                return document.activeElement === review;
            })()"#,
            )?;
            if focus != "true" {
                return Err("Review focus failed");
            }
            println!("Verified project and Review focus. Skipped orbit because Studio is hidden.");
            continue;
        }
        let scene = include_str!("../../tools/desktop/scene.js");
        window
            .eval(format!(
                r#"
            window.probe = "running";
            ({scene})(false).then(result => {{
                window.orbit = {{faces: result.faces, canvas: result.canvas, drawMs: result.drawMs}};
                window.probe = result.coverage > 0 && result.faces > 0 && result.focusRestored
                    && !result.hidden && result.drawMs.p50 > 0 ? "passed" : "failed";
            }}).catch(() => window.probe = "failed");
        "#
            ))
            .map_err(|_| "Could not start orbit")?;
        wait_for(
            &window,
            "window.probe === 'passed'",
            "Orbit or Review focus failed. Keep Studio visible.",
        )?;
        println!(
            "Verified model, orbit and Review focus {}",
            evaluate(&window, "window.orbit")?
        );
    }
    if display_check.is_some() {
        return Err("Pass an approved project folder after the display option");
    }
    Ok(())
}

pub fn start(app: AppHandle) {
    thread::spawn(move || match run(&app) {
        Ok(()) => {
            let _ = app.get_webview_window("main").unwrap().close();
        }
        Err(problem) => {
            eprintln!("{problem}");
            app.exit(1);
        }
    });
}
