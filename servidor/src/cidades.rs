//! Índice de municípios (e regiões do DF) em memória, feito dos mapas `geo/{UF}.geojson`.

use std::collections::HashSet;
use std::sync::Arc;

use serde_json::Value;

/// Máximo de itens devolvidos por busca.
const MAX_RESULTADOS: usize = 20;

pub struct Cidade {
    pub id: String,
    pub nome: String,
    pub uf: String,
    /// Nome sem acento e em minúsculas, para comparar.
    chave: String,
}

/// `^\d{7}$` (IBGE) ou `^RA-[IVXLCDM]+$` (DF). O id vira nome de arquivo.
pub fn id_valido(id: &str) -> bool {
    if let Some(romano) = id.strip_prefix("RA-") {
        return !romano.is_empty() && romano.bytes().all(|b| b"IVXLCDM".contains(&b));
    }
    id.len() == 7 && id.bytes().all(|b| b.is_ascii_digit())
}

fn sem_acento(c: char) -> char {
    match c {
        'á' | 'à' | 'â' | 'ã' | 'ä' => 'a',
        'é' | 'è' | 'ê' | 'ë' => 'e',
        'í' | 'ì' | 'î' | 'ï' => 'i',
        'ó' | 'ò' | 'ô' | 'õ' | 'ö' => 'o',
        'ú' | 'ù' | 'û' | 'ü' => 'u',
        'ç' => 'c',
        'ñ' => 'n',
        '’' => '\'', // apóstrofo tipográfico do teclado do celular
        outro => outro,
    }
}

/// Sem diferença de acento nem de maiúscula, com os espaços arrumados.
pub fn normalizar(texto: &str) -> String {
    let limpo: String = texto
        .chars()
        .filter(|c| !('\u{300}'..='\u{36f}').contains(c)) // acento decomposto
        .flat_map(char::to_lowercase)
        .map(sem_acento)
        .collect();
    limpo.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Cidades de um mapa. Feição sem id válido ou sem nome fica de fora.
pub fn do_geojson(uf: &str, mapa: &Value) -> Vec<Cidade> {
    let feicoes = mapa["features"].as_array().into_iter().flatten();
    feicoes
        .filter_map(|feicao| {
            let propriedades = &feicao["properties"];
            let id = propriedades["codarea"].as_str()?;
            let nome = propriedades["nome"].as_str()?;
            id_valido(id).then(|| Cidade {
                id: id.to_owned(),
                nome: nome.to_owned(),
                uf: uf.to_owned(),
                chave: normalizar(nome),
            })
        })
        .collect()
}

#[derive(Default)]
pub struct Indice {
    /// Em ordem alfabética (sem acento) e depois por UF.
    cidades: Vec<Arc<Cidade>>,
    ids: HashSet<String>,
}

impl Indice {
    pub fn novo(mut cidades: Vec<Arc<Cidade>>) -> Self {
        cidades.sort_by(|a, b| (&a.chave, &a.uf).cmp(&(&b.chave, &b.uf)));
        let ids = cidades.iter().map(|c| c.id.clone()).collect();
        Self { cidades, ids }
    }

    pub fn vazio(&self) -> bool {
        self.cidades.is_empty()
    }

    pub fn existe(&self, id: &str) -> bool {
        self.ids.contains(id)
    }

    /// `termo` já normalizado. Quem começa com ele vem antes de quem só o contém.
    pub fn buscar(&self, termo: &str) -> Vec<&Cidade> {
        let mut no_comeco = Vec::new();
        let mut no_meio = Vec::new();
        for cidade in &self.cidades {
            match cidade.chave.find(termo) {
                Some(0) => no_comeco.push(cidade.as_ref()),
                Some(_) if no_meio.len() < MAX_RESULTADOS => no_meio.push(cidade.as_ref()),
                _ => {}
            }
            if no_comeco.len() == MAX_RESULTADOS {
                break;
            }
        }
        no_comeco.extend(no_meio);
        no_comeco.truncate(MAX_RESULTADOS);
        no_comeco
    }
}
