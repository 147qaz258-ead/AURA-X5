use thiserror::Error;

#[derive(Debug, Error)]
pub enum AppError {
    #[error("数据库操作失败：{0}")]
    Database(#[from] rusqlite::Error),
    #[error("文件操作失败：{0}")]
    Io(#[from] std::io::Error),
    #[error("配置数据无效：{0}")]
    Json(#[from] serde_json::Error),
    #[error("加密操作失败：{0}")]
    Crypto(String),
    #[error("模型服务失败：{0}")]
    Provider(String),
    #[error("模型服务网络不可用：{0}")]
    ProviderNetwork(String),
    #[error("模型服务授权已失效")]
    ProviderAuthorization,
    #[error("找不到记录：{0}")]
    NotFound(String),
    #[error("输入无效：{0}")]
    Validation(String),
    #[error("Windows 集成失败：{0}")]
    Windows(String),
}

#[derive(Debug, Clone, serde::Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ApiError {
    pub code: String,
    pub message: String,
    pub retryable: bool,
}

impl ApiError {
    fn new(code: &str, message: String, retryable: bool) -> Self {
        Self {
            code: code.into(),
            message,
            retryable,
        }
    }
}

impl From<AppError> for ApiError {
    fn from(error: AppError) -> Self {
        let (code, retryable) = match &error {
            AppError::Database(_) => ("database_error", false),
            AppError::Io(_) => ("io_error", true),
            AppError::Json(_) => ("serialization_error", false),
            AppError::Crypto(_) => ("crypto_error", false),
            AppError::Provider(_) => ("provider_error", false),
            AppError::ProviderNetwork(_) => ("network_error", true),
            AppError::ProviderAuthorization => ("provider_authorization", false),
            AppError::NotFound(_) => ("not_found", false),
            AppError::Validation(_) => ("validation_error", false),
            AppError::Windows(_) => ("platform_error", false),
        };
        Self::new(code, error.to_string(), retryable)
    }
}

impl From<String> for ApiError {
    fn from(message: String) -> Self {
        Self::new("operation_failed", message, false)
    }
}

impl From<&str> for ApiError {
    fn from(message: &str) -> Self {
        Self::new("validation_error", message.to_string(), false)
    }
}

impl From<AppError> for String {
    fn from(value: AppError) -> Self {
        value.to_string()
    }
}

pub type AppResult<T> = Result<T, AppError>;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validation_errors_have_stable_non_retryable_contract() {
        let error = ApiError::from(AppError::Validation("日期无效".into()));
        assert_eq!(error.code, "validation_error");
        assert!(!error.retryable);
        assert!(error.message.contains("日期无效"));
    }

    #[test]
    fn network_errors_are_retryable_and_serialize_in_camel_case() {
        let error = ApiError::from(AppError::ProviderNetwork("offline".into()));
        assert_eq!(error.code, "network_error");
        assert!(error.retryable);
        let json = serde_json::to_value(error).unwrap();
        assert_eq!(json["code"], "network_error");
        assert_eq!(json["retryable"], true);
        assert_eq!(json["message"], "模型服务网络不可用：offline");
    }

    #[test]
    fn not_found_errors_have_stable_code() {
        let error = ApiError::from(AppError::NotFound("event-1".into()));
        assert_eq!(error.code, "not_found");
        assert!(!error.retryable);
    }
}
