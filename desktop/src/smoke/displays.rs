//! Move one instrumented window without changing any system display settings.
use super::{evaluate, wait_for, WebviewWindow};
use serde_json::Value;
use std::{thread, time::Duration};
use tauri::{LogicalPosition, LogicalSize, Monitor};

const PROBE: &str = include_str!("../../../tools/desktop/display.js");

fn place(
    window: &WebviewWindow,
    target: &Monitor,
    size: LogicalSize<f64>,
) -> Result<(), &'static str> {
    let scale = target.scale_factor();
    let area = target.work_area();
    let origin = area.position.to_logical::<f64>(scale);
    let space = area.size.to_logical::<f64>(scale);
    if space.width < size.width || space.height < size.height + 32. {
        return Err("Display work area is too small for the verification window");
    }
    let pos = LogicalPosition::new(
        origin.x + (space.width - size.width) / 2.,
        origin.y + (space.height - size.height - 32.) / 2.,
    );
    window
        .set_position(pos)
        .map_err(|_| "Could not move Studio")?;
    window
        .set_size(size)
        .map_err(|_| "Could not resize Studio")?;
    for _ in 0..50 {
        thread::sleep(Duration::from_millis(100));
        let current = window.current_monitor().map_err(|_| "No current display")?;
        if current
            .as_ref()
            .is_some_and(|m| m.position() == target.position() && m.scale_factor() == scale)
            && window.scale_factor().ok() == Some(scale)
            && window.inner_size().ok() == Some(size.to_physical(scale))
        {
            return Ok(());
        }
    }
    Err("Window did not reach the requested display, size and backing scale")
}

fn sample(window: &WebviewWindow, step: usize, scale: f64) -> Result<Value, &'static str> {
    window
        .eval(format!(
            "window.displayResult = null; ({PROBE})({{step: {step}, scale: {scale}}})
          .then(value => window.displayResult = value)
          .catch(() => window.displayResult = false);"
        ))
        .map_err(|_| "Could not start the display check")?;
    wait_for(
        window,
        "window.displayResult != null",
        "Studio did not finish the display check",
    )?;
    let result: Value = serde_json::from_str(&evaluate(window, "window.displayResult")?)
        .map_err(|_| "Invalid display result")?;
    if !result.is_object() {
        return Err("Display check failed. Keep the window visible with no other input.");
    }
    Ok(result)
}

pub(super) fn run(window: &WebviewWindow, resize_only: bool) -> Result<(), &'static str> {
    let hidden = evaluate(window, "document.hidden")? == "true";
    if hidden && !resize_only {
        return Err("Unlock the screen and keep Studio visible for the mixed-display check");
    }
    let first = window
        .current_monitor()
        .ok()
        .flatten()
        .ok_or("No active display")?;
    let second = if resize_only {
        first.clone()
    } else {
        window
            .available_monitors()
            .map_err(|_| "Cannot enumerate displays")?
            .into_iter()
            .find(|m| m.scale_factor() != first.scale_factor() && m.position() != first.position())
            .ok_or("Connect a second display with a different scale in extended mode")?
    };
    let mut samples = Vec::new();
    for (step, target) in [&first, &second, &first].into_iter().enumerate() {
        let size = if step == 1 && resize_only {
            LogicalSize::new(800., 560.)
        } else {
            LogicalSize::new(1024., 640.)
        };
        place(window, target, size)?;
        // A locked Mac can verify native window geometry, but WebKit suspends drawing.
        let mut result = if hidden {
            serde_json::json!({ "hidden": true })
        } else {
            sample(window, step, target.scale_factor())?
        };
        let pixels = window
            .inner_size()
            .map_err(|_| "Missing native window size")?;
        result["physical"] = serde_json::json!([pixels.width, pixels.height]);
        result["native_scale"] = window
            .scale_factor()
            .map_err(|_| "Missing backing scale")?
            .into();
        samples.push(result);
    }
    println!("Display samples {}", Value::Array(samples));
    Ok(())
}
