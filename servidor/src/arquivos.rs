//! Arquivos de `dados/` lidos sob demanda e guardados em memória enquanto não mudam.

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard};
use std::time::SystemTime;

use serde::de::IgnoredAny;

use crate::dados::Corpo;

/// Data de modificação e tamanho: mudou um dos dois, o arquivo é relido.
type Marca = (SystemTime, u64);

struct Entrada<T> {
    marca: Marca,
    /// Última versão válida lida.
    valor: Option<T>,
}

pub struct Lido<T> {
    /// Última versão válida; `None` se o arquivo nunca foi legível.
    pub valor: Option<T>,
    /// Data de modificação do arquivo que está no disco agora.
    pub modificado: SystemTime,
}

pub struct Cache<T> {
    entradas: Mutex<HashMap<PathBuf, Entrada<T>>>,
    limite: usize,
}

/// Aceita qualquer JSON válido, sem interpretar o conteúdo.
pub fn json_valido(bruto: Vec<u8>) -> Result<Corpo, String> {
    serde_json::from_slice::<IgnoredAny>(&bruto).map_err(|e| e.to_string())?;
    Ok(Corpo::novo(bruto))
}

impl<T: Clone> Cache<T> {
    /// Ao passar de `limite` arquivos, a memória é esvaziada e recomeça.
    pub fn novo(limite: usize) -> Self {
        Self {
            entradas: Mutex::default(),
            limite,
        }
    }

    fn entradas(&self) -> MutexGuard<'_, HashMap<PathBuf, Entrada<T>>> {
        // O cache continua coerente mesmo se outra thread tiver entrado em pânico.
        self.entradas.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// `None` se o arquivo não existe. Conteúdo inválido mantém a versão anterior.
    /// Faz E/S de disco, então deve rodar fora das threads assíncronas.
    pub fn ler(
        &self,
        caminho: &Path,
        interpretar: fn(Vec<u8>) -> Result<T, String>,
    ) -> Option<Lido<T>> {
        let marca = fs::metadata(caminho).and_then(|m| Ok((m.modified()?, m.len())));
        let Ok(marca) = marca else {
            self.entradas().remove(caminho);
            return None;
        };
        let modificado = marca.0;
        let anterior = match self.entradas().get(caminho) {
            Some(e) if e.marca == marca => {
                let valor = e.valor.clone();
                return Some(Lido { valor, modificado });
            }
            Some(e) => e.valor.clone(),
            None => None,
        };
        // Falha de leitura não vai para o cache: o próximo pedido tenta de novo.
        let Ok(bruto) = fs::read(caminho) else {
            let valor = anterior;
            return Some(Lido { valor, modificado });
        };
        let valor = match interpretar(bruto) {
            Ok(valor) => Some(valor),
            Err(e) => {
                crate::dados::avisar(caminho, &e);
                anterior
            }
        };
        let mut entradas = self.entradas();
        if entradas.len() >= self.limite && !entradas.contains_key(caminho) {
            entradas.clear();
        }
        let entrada = Entrada {
            marca,
            valor: valor.clone(),
        };
        entradas.insert(caminho.to_path_buf(), entrada);
        Some(Lido { valor, modificado })
    }
}
