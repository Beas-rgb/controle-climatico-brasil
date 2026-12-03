//! Leitura de `dados/` para a memória, já serializados nos bytes de cada resposta.
//!
//! O conteúdo é tratado como JSON opaco: só se exige o que o roteamento precisa,
//! para o coletor poder acrescentar campos sem quebrar o servidor.

use std::collections::HashMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::SystemTime;

use axum::body::Bytes;
use flate2::Compression;
use flate2::write::GzEncoder;
use serde::de::IgnoredAny;
use serde_json::{Value, json};

use crate::cidades::{self, Cidade, Indice};

/// Abaixo disto a resposta já cabe num pacote: comprimir não compensa.
const MINIMO_GZIP: usize = 1400;

/// Corpo de resposta pronto: o JSON e, quando vale a pena, a cópia em gzip.
/// A compressão é feita uma vez por versão do dado, não a cada pedido.
#[derive(Clone)]
pub struct Corpo {
    pub plano: Bytes,
    pub gzip: Option<Bytes>,
}

impl Corpo {
    pub fn novo(plano: impl Into<Bytes>) -> Self {
        let plano = plano.into();
        let gzip = (plano.len() >= MINIMO_GZIP)
            .then(|| comprimir(&plano))
            .flatten();
        Self { plano, gzip }
    }
}

fn comprimir(dados: &[u8]) -> Option<Bytes> {
    let mut gzip = GzEncoder::new(Vec::new(), Compression::default());
    gzip.write_all(dados).ok()?;
    let mut saida = gzip.finish().ok()?;
    saida.shrink_to_fit();
    (saida.len() < dados.len()).then(|| Bytes::from(saida))
}

/// Respostas prontas derivadas de `snapshot.json`.
pub struct Snapshot {
    pub saude: Corpo,
    pub brasil: Corpo,
    pub alertas: Corpo,
    pub fontes: Corpo,
    pub estados: Corpo,
    /// Estado completo por sigla em maiúsculas.
    pub por_uf: HashMap<String, Corpo>,
}

#[derive(Clone, Default)]
pub struct Dados {
    pub snapshot: Option<Arc<Snapshot>>,
    /// GeoJSON por chave em maiúsculas: "BRASIL" ou a sigla da UF.
    pub geo: HashMap<String, Corpo>,
    /// Cidades de cada mapa de UF, e o índice de todas elas.
    cidades_por_uf: HashMap<String, Arc<Vec<Arc<Cidade>>>>,
    pub indice: Arc<Indice>,
}

/// Confere o mapa e, se for o de uma UF, extrai as cidades dele.
fn ler_mapa(chave: &str, bruto: &[u8]) -> Result<Option<Vec<Arc<Cidade>>>, String> {
    if chave.len() != 2 {
        serde_json::from_slice::<IgnoredAny>(bruto).map_err(|e| e.to_string())?;
        return Ok(None);
    }
    let mapa: Value = serde_json::from_slice(bruto).map_err(|e| e.to_string())?;
    let lista = cidades::do_geojson(chave, &mapa);
    Ok(Some(lista.into_iter().map(Arc::new).collect()))
}

fn serializar(valor: &Value) -> Corpo {
    Corpo::novo(valor.to_string())
}

fn montar_snapshot(bruto: &[u8]) -> Result<Snapshot, String> {
    let raiz: Value = serde_json::from_slice(bruto).map_err(|e| e.to_string())?;
    let gerado_em = raiz["gerado_em"]
        .as_str()
        .ok_or("campo \"gerado_em\" ausente")?;
    // Snapshot sem "fontes" (formato antigo) vale como lista vazia.
    let fontes = raiz["fontes"].as_array().cloned().unwrap_or_default();
    let fontes_ok = fontes.iter().filter(|f| f["ok"] == true).count();
    let brasil = &raiz["brasil"];
    if !brasil.is_object() {
        return Err("campo \"brasil\" ausente".into());
    }
    let alertas = &raiz["alertas"];
    if !alertas.is_array() {
        return Err("campo \"alertas\" ausente".into());
    }
    let estados = raiz["estados"]
        .as_array()
        .ok_or("campo \"estados\" ausente")?;

    let mut por_uf = HashMap::new();
    let mut leves = Vec::with_capacity(estados.len());
    for estado in estados {
        let uf = estado["uf"].as_str().ok_or("estado sem \"uf\"")?;
        por_uf.insert(uf.to_ascii_uppercase(), serializar(estado));
        let mut leve = estado.clone();
        if let Some(objeto) = leve.as_object_mut() {
            objeto.remove("mesorregioes");
        }
        leves.push(leve);
    }

    Ok(Snapshot {
        saude: serializar(&json!({
            "ok": true, "gerado_em": gerado_em, "carregado": true,
            "fontes_ok": fontes_ok, "fontes_total": fontes.len()
        })),
        fontes: serializar(&Value::Array(fontes)),
        brasil: serializar(brasil),
        alertas: serializar(alertas),
        estados: serializar(&Value::Array(leves)),
        por_uf,
    })
}

/// Acompanha a data de modificação (e o tamanho) de cada arquivo já lido.
pub struct Carregador {
    pasta: PathBuf,
    vistos: HashMap<PathBuf, (SystemTime, u64)>,
}

impl Carregador {
    pub fn novo(pasta: PathBuf) -> Self {
        Self {
            pasta,
            vistos: HashMap::new(),
        }
    }

    /// Conteúdo do arquivo, só se mudou desde a última leitura.
    /// Falha de leitura não é registrada: tenta de novo no próximo ciclo.
    fn ler_se_mudou(&mut self, caminho: &Path) -> Option<Vec<u8>> {
        let meta = fs::metadata(caminho).ok()?;
        let marca = (meta.modified().ok()?, meta.len());
        if self.vistos.get(caminho) == Some(&marca) {
            return None;
        }
        let bruto = fs::read(caminho).ok()?;
        self.vistos.insert(caminho.to_path_buf(), marca);
        Some(bruto)
    }

    /// Nova versão dos dados, ou `None` se nada válido mudou.
    /// Arquivo inválido ou removido mantém a versão anterior.
    pub fn atualizar(&mut self, atual: &Dados) -> Option<Dados> {
        let mut novo = atual.clone();
        let mut mudou = false;
        let mut mudaram_cidades = false;

        // Os mapas primeiro, para já estarem lá quando o snapshot aparecer.
        let entradas = fs::read_dir(self.pasta.join("geo"));
        for entrada in entradas.into_iter().flatten().flatten() {
            let caminho = entrada.path();
            if caminho.extension().is_none_or(|e| e != "geojson") {
                continue;
            }
            let Some(chave) = caminho.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            let chave = chave.to_ascii_uppercase();
            let Some(bruto) = self.ler_se_mudou(&caminho) else {
                continue;
            };
            match ler_mapa(&chave, &bruto) {
                Ok(lista) => {
                    if let Some(lista) = lista {
                        novo.cidades_por_uf.insert(chave.clone(), Arc::new(lista));
                        mudaram_cidades = true;
                    }
                    novo.geo.insert(chave, Corpo::novo(bruto));
                    mudou = true;
                }
                Err(e) => avisar(&caminho, &e),
            }
        }
        if mudaram_cidades {
            let listas = novo.cidades_por_uf.values();
            let todas = listas.flat_map(|lista| lista.iter().cloned()).collect();
            novo.indice = Arc::new(Indice::novo(todas));
        }

        let caminho = self.pasta.join("snapshot.json");
        if let Some(bruto) = self.ler_se_mudou(&caminho) {
            match montar_snapshot(&bruto) {
                Ok(snapshot) => {
                    novo.snapshot = Some(Arc::new(snapshot));
                    mudou = true;
                }
                Err(e) => avisar(&caminho, &e),
            }
        }

        mudou.then_some(novo)
    }
}

pub fn avisar(caminho: &Path, erro: &str) {
    eprintln!(
        "aviso: {} inválido, mantendo a versão anterior ({erro})",
        caminho.display()
    );
}
