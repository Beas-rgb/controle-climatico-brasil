//! Rotas das camadas animadas (contrato v3.4, fase B): `dados/camadas/`, só leitura.
//!
//! O índice e os avisos saem byte a byte. Imagens são lidas do disco a cada pedido, sem cópia na
//! memória; os nomes aceitos são fechados, e link simbólico não é seguido.

use std::fs;
use std::io::Read;
use std::path::{Path as Caminho, PathBuf};
use std::sync::Arc;

use axum::Router;
use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;

use crate::arquivos::{Cache, json_valido};
use crate::dados::Corpo;

const INDICE_VAZIO: &[u8] = br#"{"gerado_em":null,"camadas":{}}"#;
/// O coletor recusa download acima de 5 MB; nada maior que isso é servido.
const MAXIMO_BYTES: u64 = 5 * 1024 * 1024;
const COBERTURA: &str = "cobertura.png";

pub struct Camadas {
    raiz: PathBuf,
    textos: Cache<Corpo>,
    vento: Cache<Corpo>,
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Tipo {
    Jpeg,
    Png,
    Json,
}

/// Camada e nome conferidos: só daqui sai um caminho para o disco.
#[derive(Debug)]
struct Pedido {
    camada: &'static str,
    nome: String,
    tipo: Tipo,
    cobertura: bool,
}

/// `AAAAMMDDTHHMMZ.ext`, com a extensão da camada; no radar, também `cobertura.png`.
fn interpretar(camada: &str, nome: &str) -> Option<Pedido> {
    let (camada, extensao, tipo) = match camada {
        "satelite" => ("satelite", ".jpg", Tipo::Jpeg),
        "radar" => ("radar", ".png", Tipo::Png),
        "vento" => ("vento", ".json", Tipo::Json),
        _ => return None,
    };
    let cobertura = camada == "radar" && nome == COBERTURA;
    let quadro = nome.strip_suffix(extensao).is_some_and(|base| {
        let b = base.as_bytes();
        b.len() == 14
            && b[8] == b'T'
            && b[13] == b'Z'
            && b[..8].iter().chain(&b[9..13]).all(u8::is_ascii_digit)
    });
    (quadro || cobertura).then(|| Pedido {
        camada,
        nome: nome.to_owned(),
        tipo,
        cobertura,
    })
}

/// Existe e não é link (o `metadata` não segue o link).
fn sem_link(caminho: &Caminho, pasta: bool) -> bool {
    fs::symlink_metadata(caminho).is_ok_and(|m| if pasta { m.is_dir() } else { m.is_file() })
}

impl Camadas {
    pub fn novo(dados: &Caminho) -> Self {
        Self {
            raiz: dados.join("camadas"),
            textos: Cache::novo(4),
            vento: Cache::novo(24),
        }
    }

    /// Faz E/S de disco, então deve rodar fora das threads assíncronas.
    fn texto(&self, nome: &str) -> Option<Corpo> {
        let caminho = self.raiz.join(nome);
        if !sem_link(&self.raiz, true) || !sem_link(&caminho, false) {
            return None;
        }
        self.textos.ler(&caminho, json_valido)?.valor
    }

    fn quadro(&self, pedido: &Pedido) -> Option<Corpo> {
        let pasta = self.raiz.join(pedido.camada);
        let caminho = pasta.join(&pedido.nome);
        if !sem_link(&self.raiz, true) || !sem_link(&pasta, true) || !sem_link(&caminho, false) {
            return None;
        }
        let tamanho = fs::metadata(&caminho).ok()?.len();
        if tamanho == 0 || tamanho > MAXIMO_BYTES {
            return None;
        }
        if pedido.tipo == Tipo::Json {
            return self.vento.ler(&caminho, json_valido)?.valor;
        }
        let mut bruto = Vec::with_capacity(tamanho as usize);
        fs::File::open(&caminho)
            .ok()?
            .take(MAXIMO_BYTES)
            .read_to_end(&mut bruto)
            .ok()?;
        // Imagem não passa pelo gzip: já é comprimida.
        Some(Corpo {
            plano: Bytes::from(bruto),
            gzip: None,
        })
    }
}

fn indisponivel() -> Response {
    crate::erro(StatusCode::INTERNAL_SERVER_ERROR, "Erro interno")
}

async fn indice(State(camadas): State<Arc<Camadas>>, pedido: HeaderMap) -> Response {
    match tokio::task::spawn_blocking(move || camadas.texto("indice.json")).await {
        Ok(Some(corpo)) => crate::dado(&pedido, &corpo),
        Ok(None) => crate::json(StatusCode::OK, Bytes::from_static(INDICE_VAZIO)),
        Err(_) => indisponivel(),
    }
}

/// Sem arquivo é 404, e não uma lista vazia: "não sei" é diferente de "não há aviso".
async fn avisos(State(camadas): State<Arc<Camadas>>, pedido: HeaderMap) -> Response {
    match tokio::task::spawn_blocking(move || camadas.texto("avisos.json")).await {
        Ok(Some(corpo)) => crate::dado(&pedido, &corpo),
        Ok(None) => crate::erro(StatusCode::NOT_FOUND, "Avisos ainda não disponíveis"),
        Err(_) => indisponivel(),
    }
}

async fn quadro(
    State(camadas): State<Arc<Camadas>>,
    Path((camada, nome)): Path<(String, String)>,
    cabecalhos: HeaderMap,
) -> Response {
    let nao_ha = || crate::erro(StatusCode::NOT_FOUND, "Quadro não encontrado");
    let Some(pedido) = interpretar(&camada, &nome) else {
        return nao_ha();
    };
    let (tipo, cobertura) = (pedido.tipo, pedido.cobertura);
    let corpo = match tokio::task::spawn_blocking(move || camadas.quadro(&pedido)).await {
        Ok(Some(corpo)) => corpo,
        Ok(None) => return nao_ha(),
        Err(_) => return indisponivel(),
    };
    let mut resposta = match tipo {
        Tipo::Json => crate::dado(&cabecalhos, &corpo),
        Tipo::Jpeg | Tipo::Png => (StatusCode::OK, corpo.plano).into_response(),
    };
    let (conteudo, cache) = match tipo {
        // Nova rodada regrava a mesma validade, e a cobertura muda no mesmo nome.
        Tipo::Json => ("application/json; charset=utf-8", "no-cache"),
        Tipo::Png if cobertura => ("image/png", "no-cache"),
        Tipo::Png => ("image/png", "public, max-age=3600, immutable"),
        Tipo::Jpeg => ("image/jpeg", "public, max-age=3600, immutable"),
    };
    let saida = resposta.headers_mut();
    saida.insert(header::CONTENT_TYPE, HeaderValue::from_static(conteudo));
    saida.insert(header::CACHE_CONTROL, HeaderValue::from_static(cache));
    saida.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    resposta
}

pub fn rotas<S: Clone + Send + Sync + 'static>(dados: &Caminho) -> Router<S> {
    Router::new()
        .route("/api/camadas", get(indice))
        .route("/api/camadas/avisos", get(avisos))
        .route("/api/camadas/{camada}/{arquivo}", get(quadro))
        .with_state(Arc::new(Camadas::novo(dados)))
}

#[cfg(test)]
mod testes {
    use super::interpretar;

    #[test]
    fn so_aceita_os_nomes_do_contrato() {
        for (camada, nome) in [
            ("satelite", "20261201T0010Z.jpg"),
            ("radar", "20261201T0010Z.png"),
            ("radar", "cobertura.png"),
            ("vento", "20261201T0000Z.json"),
        ] {
            assert!(interpretar(camada, nome).is_some(), "{camada}/{nome}");
        }
        for (camada, nome) in [
            ("satelite", "20261201T0010Z.png"),
            ("satelite", "cobertura.png"),
            ("vento", "indice.json"),
            ("parcial", "vento.json"),
            ("..", "indice.json"),
            ("radar", "../indice.json"),
            ("radar", "20261201T0010Z.png.tmp"),
            ("radar", "2026120aT0010Z.png"),
            ("radar", "20261201T0010Z.PNG"),
            ("radar", "２0261201T0010Z.png"),
        ] {
            assert!(interpretar(camada, nome).is_none(), "{camada}/{nome}");
        }
    }
}
