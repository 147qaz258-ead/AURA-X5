use std::{fs, path::Path};

use aes_gcm::{
    Aes256Gcm, Nonce,
    aead::{Aead, KeyInit},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use rand::{RngCore, rngs::OsRng};
use zeroize::Zeroizing;

use crate::error::{AppError, AppResult};

const SERVICE: &str = "Personal Timeline";
const AURA_SERVICE: &str = "AURA Desktop Console";
const MASTER_KEY_ACCOUNT: &str = "local-encryption-master-key";
const PROVIDER_KEY_ACCOUNT: &str = "vision-provider-api-key";

#[derive(Clone)]
pub struct CryptoStore {
    master_key: std::sync::Arc<Zeroizing<Vec<u8>>>,
}

impl CryptoStore {
    pub fn load_or_create() -> AppResult<Self> {
        let entry = keyring::Entry::new(SERVICE, MASTER_KEY_ACCOUNT)
            .map_err(|error| AppError::Crypto(error.to_string()))?;
        let master_key = match entry.get_password() {
            Ok(encoded) => STANDARD
                .decode(encoded)
                .map_err(|error| AppError::Crypto(format!("主密钥格式错误：{error}")))?,
            Err(keyring::Error::NoEntry) => {
                let mut key = vec![0_u8; 32];
                OsRng.fill_bytes(&mut key);
                entry
                    .set_password(&STANDARD.encode(&key))
                    .map_err(|error| {
                        AppError::Crypto(format!("无法写入 Windows 凭据管理器：{error}"))
                    })?;
                key
            }
            Err(error) => {
                return Err(AppError::Crypto(format!(
                    "无法读取 Windows 凭据管理器：{error}"
                )));
            }
        };
        if master_key.len() != 32 {
            return Err(AppError::Crypto("主密钥长度不是 256 位".into()));
        }
        Ok(Self {
            master_key: std::sync::Arc::new(Zeroizing::new(master_key)),
        })
    }

    pub fn database_key_hex(&self) -> String {
        hex::encode(self.master_key.as_slice())
    }

    #[cfg(test)]
    pub(crate) fn ephemeral_for_test() -> Self {
        Self {
            master_key: std::sync::Arc::new(Zeroizing::new(vec![0x11_u8; 32])),
        }
    }

    pub fn encrypt_to_file(&self, plaintext: &[u8], path: &Path) -> AppResult<()> {
        let cipher = Aes256Gcm::new_from_slice(self.master_key.as_slice())
            .map_err(|error| AppError::Crypto(error.to_string()))?;
        let mut nonce_bytes = [0_u8; 12];
        OsRng.fill_bytes(&mut nonce_bytes);
        let ciphertext = cipher
            .encrypt(Nonce::from_slice(&nonce_bytes), plaintext)
            .map_err(|error| AppError::Crypto(format!("截图加密失败：{error}")))?;
        let mut envelope = Vec::with_capacity(4 + nonce_bytes.len() + ciphertext.len());
        envelope.extend_from_slice(b"PTM1");
        envelope.extend_from_slice(&nonce_bytes);
        envelope.extend_from_slice(&ciphertext);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(path, envelope)?;
        Ok(())
    }

    pub fn decrypt_file(&self, path: &Path) -> AppResult<Vec<u8>> {
        let envelope = fs::read(path)?;
        if envelope.len() < 16 || &envelope[..4] != b"PTM1" {
            return Err(AppError::Crypto("截图文件头无效".into()));
        }
        let cipher = Aes256Gcm::new_from_slice(self.master_key.as_slice())
            .map_err(|error| AppError::Crypto(error.to_string()))?;
        cipher
            .decrypt(Nonce::from_slice(&envelope[4..16]), &envelope[16..])
            .map_err(|error| AppError::Crypto(format!("截图解密失败：{error}")))
    }

    pub fn save_provider_api_key(&self, value: &str) -> AppResult<()> {
        keyring::Entry::new(AURA_SERVICE, PROVIDER_KEY_ACCOUNT)
            .map_err(|error| AppError::Crypto(error.to_string()))?
            .set_password(value)
            .map_err(|error| AppError::Crypto(format!("无法保存模型密钥：{error}")))
    }

    pub fn provider_api_key(&self) -> AppResult<Option<Zeroizing<String>>> {
        let entry = keyring::Entry::new(AURA_SERVICE, PROVIDER_KEY_ACCOUNT)
            .map_err(|error| AppError::Crypto(error.to_string()))?;
        match entry.get_password() {
            Ok(value) => Ok(Some(Zeroizing::new(value))),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(error) => Err(AppError::Crypto(format!("无法读取模型密钥：{error}"))),
        }
    }

    pub fn delete_provider_api_key(&self) -> AppResult<()> {
        let entry = keyring::Entry::new(AURA_SERVICE, PROVIDER_KEY_ACCOUNT)
            .map_err(|error| AppError::Crypto(error.to_string()))?;
        match entry.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(error) => Err(AppError::Crypto(format!("无法删除模型密钥：{error}"))),
        }
    }
}
