use serde::Serialize;
use tauri::{
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, WebviewUrl,
    webview::{NewWindowResponse, PageLoadEvent, WebviewBuilder},
};
use url::Url;

#[derive(Clone, Serialize)]
struct BrowserNavigationPayload {
    label: String,
    url: String,
}

#[derive(Clone, Serialize)]
struct BrowserLoadPayload {
    label: String,
    url: String,
    loading: bool,
}

#[derive(Clone, Serialize)]
struct BrowserTitlePayload {
    label: String,
    title: String,
}

#[derive(Clone, Serialize)]
struct BrowserOpenRequestPayload {
    url: String,
}

fn validate_label(label: &str) -> Result<(), String> {
    if !label.starts_with("browser-")
        || label.len() > 96
        || !label.chars().all(|character| {
            character.is_ascii_alphanumeric() || matches!(character, '-' | '_' | '/' | ':')
        })
    {
        return Err("Invalid in-app browser tab identifier".into());
    }
    Ok(())
}

fn parse_browser_url(raw_url: &str) -> Result<Url, String> {
    let url = Url::parse(raw_url.trim()).map_err(|_| "请输入有效的网址".to_string())?;
    if !matches!(url.scheme(), "http" | "https") || url.host_str().is_none() {
        return Err("内置浏览器仅支持 HTTP 和 HTTPS 网页".into());
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err("网址中不能包含登录凭据".into());
    }
    Ok(url)
}

fn validate_bounds(x: f64, y: f64, width: f64, height: f64) -> Result<(), String> {
    if !x.is_finite()
        || !y.is_finite()
        || !width.is_finite()
        || !height.is_finite()
        || x < 0.0
        || y < 0.0
        || width < 1.0
        || height < 1.0
    {
        return Err("Invalid in-app browser viewport bounds".into());
    }
    Ok(())
}

#[tauri::command]
pub async fn browser_create_tab(
    app: AppHandle,
    label: String,
    url: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    visible: bool,
) -> Result<(), String> {
    validate_label(&label)?;
    validate_bounds(x, y, width, height)?;
    let parsed_url = parse_browser_url(&url)?;
    let parent_window = app
        .get_window("main")
        .ok_or_else(|| "主窗口当前不可用".to_string())?;

    if let Some(webview) = app.get_webview(&label) {
        webview
            .navigate(parsed_url)
            .map_err(|error| error.to_string())?;
        webview
            .set_position(LogicalPosition::new(x, y))
            .map_err(|error| error.to_string())?;
        webview
            .set_size(LogicalSize::new(width, height))
            .map_err(|error| error.to_string())?;
        if visible {
            webview.show().map_err(|error| error.to_string())?;
            webview.set_focus().map_err(|error| error.to_string())?;
        } else {
            webview.hide().map_err(|error| error.to_string())?;
        }
        return Ok(());
    }

    let navigation_app = app.clone();
    let navigation_label = label.clone();
    let page_app = app.clone();
    let page_label = label.clone();
    let title_app = app.clone();
    let title_label = label.clone();
    let popup_app = app.clone();

    let builder = WebviewBuilder::new(label.clone(), WebviewUrl::External(parsed_url))
        .on_navigation(move |url| {
            if !matches!(url.scheme(), "http" | "https") || url.host_str().is_none() {
                return false;
            }
            let _ = navigation_app.emit_to(
                "main",
                "browser-navigation",
                BrowserNavigationPayload {
                    label: navigation_label.clone(),
                    url: url.to_string(),
                },
            );
            true
        })
        .on_page_load(move |_webview, payload| {
            let _ = page_app.emit_to(
                "main",
                "browser-page-load",
                BrowserLoadPayload {
                    label: page_label.clone(),
                    url: payload.url().to_string(),
                    loading: matches!(payload.event(), PageLoadEvent::Started),
                },
            );
        })
        .on_document_title_changed(move |_webview, title| {
            let _ = title_app.emit_to(
                "main",
                "browser-title",
                BrowserTitlePayload {
                    label: title_label.clone(),
                    title,
                },
            );
        })
        .on_new_window(move |url, _features| {
            let _ = popup_app.emit_to(
                "main",
                "browser-open-request",
                BrowserOpenRequestPayload {
                    url: url.to_string(),
                },
            );
            NewWindowResponse::Deny
        });

    let webview = parent_window
        .add_child(
            builder,
            LogicalPosition::new(x, y),
            LogicalSize::new(width, height),
        )
        .map_err(|error| error.to_string())?;

    if visible {
        webview.show().map_err(|error| error.to_string())?;
        webview.set_focus().map_err(|error| error.to_string())?;
    } else {
        webview.hide().map_err(|error| error.to_string())?;
    }

    Ok(())
}

#[tauri::command]
pub fn browser_set_bounds(
    app: AppHandle,
    label: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    visible: bool,
) -> Result<(), String> {
    validate_label(&label)?;
    validate_bounds(x, y, width, height)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    webview
        .set_position(LogicalPosition::new(x, y))
        .map_err(|error| error.to_string())?;
    webview
        .set_size(LogicalSize::new(width, height))
        .map_err(|error| error.to_string())?;
    if visible {
        webview.show().map_err(|error| error.to_string())?;
    } else {
        webview.hide().map_err(|error| error.to_string())?;
    }
    Ok(())
}

#[tauri::command]
pub fn browser_set_visible(app: AppHandle, label: String, visible: bool) -> Result<(), String> {
    validate_label(&label)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    if visible {
        webview.show().map_err(|error| error.to_string())?;
        webview.set_focus().map_err(|error| error.to_string())?;
    } else {
        webview.hide().map_err(|error| error.to_string())?;
    }
    Ok(())
}

#[tauri::command]
pub fn browser_focus_tab(app: AppHandle, label: String) -> Result<(), String> {
    validate_label(&label)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    webview.set_focus().map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_navigate(app: AppHandle, label: String, url: String) -> Result<(), String> {
    validate_label(&label)?;
    let parsed_url = parse_browser_url(&url)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    webview
        .navigate(parsed_url)
        .map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_go_back(app: AppHandle, label: String) -> Result<(), String> {
    validate_label(&label)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    webview
        .eval("window.history.back()")
        .map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_go_forward(app: AppHandle, label: String) -> Result<(), String> {
    validate_label(&label)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    webview
        .eval("window.history.forward()")
        .map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_reload(app: AppHandle, label: String) -> Result<(), String> {
    validate_label(&label)?;
    let webview = app
        .get_webview(&label)
        .ok_or_else(|| "浏览器标签页尚未创建".to_string())?;
    webview.reload().map_err(|error| error.to_string())
}

#[tauri::command]
pub fn browser_close_tab(app: AppHandle, label: String) -> Result<(), String> {
    validate_label(&label)?;
    if let Some(webview) = app.get_webview(&label) {
        webview.close().map_err(|error| error.to_string())?;
    }
    Ok(())
}
