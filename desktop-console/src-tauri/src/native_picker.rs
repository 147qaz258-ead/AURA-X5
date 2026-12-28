//! Native Windows folder/file picker commands without introducing extra Cargo dependencies.

#[cfg(windows)]
fn run_powershell_picker(script: &str) -> Result<Option<String>, String> {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    let full_script = format!(
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; \
         Add-Type -AssemblyName System.Windows.Forms; \
         {script}"
    );
    let output = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-STA",
            "-Command",
            &full_script,
        ])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map_err(|e| format!("无法打开系统选择对话框：{e}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        return Err(if stderr.is_empty() {
            "系统选择对话框未能启动".into()
        } else {
            format!("系统选择对话框异常：{stderr}")
        });
    }

    let selected = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if selected.is_empty() {
        Ok(None)
    } else {
        Ok(Some(selected))
    }
}

fn escape_ps_single_quoted(value: &str) -> String {
    value.replace('\'', "''")
}

#[tauri::command]
pub async fn pick_local_folder(title: Option<String>) -> Result<Option<String>, String> {
    #[cfg(windows)]
    {
        let label = escape_ps_single_quoted(title.as_deref().unwrap_or("选择本地文件夹"));
        let script = format!(
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; \
             $d.Description = '{label}'; \
             $d.UseDescriptionForTitle = $true; \
             if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {{ Write-Output $d.SelectedPath }}"
        );
        tauri::async_runtime::spawn_blocking(move || run_powershell_picker(&script))
            .await
            .map_err(|e| format!("选择文件夹任务中断：{e}"))?
    }
    #[cfg(not(windows))]
    {
        let _ = title;
        Err("系统文件夹选择器仅支持 Windows 桌面端".into())
    }
}

#[tauri::command]
pub async fn pick_local_file(
    title: Option<String>,
    extensions: Option<Vec<String>>,
) -> Result<Option<String>, String> {
    #[cfg(windows)]
    {
        let label = escape_ps_single_quoted(title.as_deref().unwrap_or("选择本地文件"));
        let filter = match extensions {
            Some(exts) if !exts.is_empty() => {
                let patterns: Vec<String> = exts
                    .into_iter()
                    .map(|e| e.trim().trim_start_matches('.').to_string())
                    .filter(|e| !e.is_empty() && e.chars().all(|c| c.is_ascii_alphanumeric()))
                    .map(|e| format!("*.{e}"))
                    .collect();
                if patterns.is_empty() {
                    "所有文件 (*.*)|*.*".to_string()
                } else {
                    let joined = patterns.join(";");
                    format!("支持的文件 ({joined})|{joined}|所有文件 (*.*)|*.*")
                }
            }
            _ => "所有文件 (*.*)|*.*".to_string(),
        };
        let safe_filter = escape_ps_single_quoted(&filter);
        let script = format!(
            "$d = New-Object System.Windows.Forms.OpenFileDialog; \
             $d.Title = '{label}'; \
             $d.Filter = '{safe_filter}'; \
             if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {{ Write-Output $d.FileName }}"
        );
        tauri::async_runtime::spawn_blocking(move || run_powershell_picker(&script))
            .await
            .map_err(|e| format!("选择文件任务中断：{e}"))?
    }
    #[cfg(not(windows))]
    {
        let _ = (title, extensions);
        Err("系统文件选择器仅支持 Windows 桌面端".into())
    }
}
