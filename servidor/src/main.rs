//! Servidor HTTP do Controle Climático: API a partir de `dados/` e o frontend compilado.
//! Contrato em orquestracao/CONTRATO.md. Compilado e executado só em Docker (Linux).

mod arquivos;
mod camadas;
mod cidades;
mod dados;
mod municipios;
mod previsao;

use std::net::{Ipv4Addr, SocketAddr};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::{Arc, RwLock};
use std::time::Duration;

use axum::Router;
use axum::body::Bytes;
use axum::extract::{Path, Request, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, Uri, header};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get};
use axum::serve::ListenerExt;
use tokio::signal::unix::{SignalKind, signal};
use tower_http::services::{ServeDir, ServeFile};

use crate::dados::{Carregador, Corpo, Dados, Snapshot};
use crate::municipios::{Municipios, Resposta};
use crate::previsao::{Previsoes, Resposta as RespostaPrevisao};

const INTERVALO_RECARGA: Duration = Duration::from_secs(2);

type Memoria = Arc<RwLock<Arc<Dados>>>;

#[derive(Clone)]
struct Estado {
    memoria: Memoria,
    municipios: Arc<Municipios>,
    previsoes: Arc<Previsoes>,
}

struct Opcoes {
    porta: u16,
    dados: PathBuf,
    frontend: PathBuf,
    /// Encerra quando a entrada padrão fecha: o run.py usa isso para que o
    /// container não sobreviva a ele, mesmo se for morto à força.
    parar_com_stdin: bool,
}

fn ler_opcoes() -> Result<Opcoes, String> {
    let mut opcoes = Opcoes {
        porta: 8000,
        dados: PathBuf::from("/app/dados"),
        frontend: PathBuf::from("/app/frontend"),
        parar_com_stdin: false,
    };
    let mut args = std::env::args().skip(1);
    while let Some(nome) = args.next() {
        if nome == "--parar-com-stdin" {
            opcoes.parar_com_stdin = true;
            continue;
        }
        let valor = args.next().ok_or(format!("falta o valor de {nome}"))?;
        match nome.as_str() {
            "--porta" => {
                opcoes.porta = valor
                    .parse()
                    .map_err(|_| format!("porta inválida: {valor}"))?;
            }
            "--dados" => opcoes.dados = valor.into(),
            "--frontend" => opcoes.frontend = valor.into(),
            _ => return Err(format!("opção desconhecida: {nome}")),
        }
    }
    Ok(opcoes)
}

fn json(status: StatusCode, corpo: Bytes) -> Response {
    let cabecalhos = [
        (header::CONTENT_TYPE, "application/json; charset=utf-8"),
        (header::CACHE_CONTROL, "no-store"),
    ];
    (status, cabecalhos, corpo).into_response()
}

fn erro(status: StatusCode, mensagem: &str) -> Response {
    let corpo = serde_json::json!({ "erro": mensagem }).to_string();
    json(status, corpo.into())
}

fn atual(memoria: &Memoria) -> Arc<Dados> {
    memoria.read().expect("trava dos dados").clone()
}

fn sem_dados() -> Response {
    erro(StatusCode::SERVICE_UNAVAILABLE, "Dados ainda não coletados")
}

/// `Accept-Encoding` inclui gzip, e sem `q=0`?
fn aceita_gzip(pedido: &HeaderMap) -> bool {
    pedido
        .get_all(header::ACCEPT_ENCODING)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .any(|item| {
            let mut partes = item.split(';').map(str::trim);
            let nome = partes.next().unwrap_or_default();
            nome.eq_ignore_ascii_case("gzip")
                && !partes.any(|p| {
                    p.strip_prefix("q=")
                        .and_then(|q| q.parse::<f32>().ok())
                        .is_some_and(|q| q <= 0.0)
                })
        })
}

/// 200 com o dado pronto, em gzip se o cliente aceitar. O JSON é o mesmo.
fn dado(pedido: &HeaderMap, corpo: &Corpo) -> Response {
    let Some(gzip) = &corpo.gzip else {
        return json(StatusCode::OK, corpo.plano.clone());
    };
    let comprimir = aceita_gzip(pedido);
    let enviar = if comprimir { gzip } else { &corpo.plano };
    let mut resposta = json(StatusCode::OK, enviar.clone());
    let cabecalhos = resposta.headers_mut();
    cabecalhos.insert(header::VARY, HeaderValue::from_static("accept-encoding"));
    if comprimir {
        cabecalhos.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
    }
    resposta
}

/// Responde com um trecho do snapshot, ou 503 se ainda não há um.
fn do_snapshot(estado: &Estado, pedido: &HeaderMap, trecho: fn(&Snapshot) -> &Corpo) -> Response {
    match &atual(&estado.memoria).snapshot {
        Some(s) => dado(pedido, trecho(s)),
        None => sem_dados(),
    }
}

async fn saude(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    match &atual(&estado.memoria).snapshot {
        Some(s) => dado(&pedido, &s.saude),
        None => json(
            StatusCode::OK,
            Bytes::from_static(
                br#"{"ok":true,"gerado_em":null,"carregado":false,"fontes_ok":0,"fontes_total":0}"#,
            ),
        ),
    }
}

async fn brasil(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    do_snapshot(&estado, &pedido, |s| &s.brasil)
}

async fn alertas(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    do_snapshot(&estado, &pedido, |s| &s.alertas)
}

async fn fontes(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    do_snapshot(&estado, &pedido, |s| &s.fontes)
}

async fn estados(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    do_snapshot(&estado, &pedido, |s| &s.estados)
}

async fn um_estado(
    State(estado): State<Estado>,
    Path(uf): Path<String>,
    pedido: HeaderMap,
) -> Response {
    let dados = atual(&estado.memoria);
    let Some(snapshot) = &dados.snapshot else {
        return sem_dados();
    };
    match snapshot.por_uf.get(&uf.to_ascii_uppercase()) {
        Some(corpo) => dado(&pedido, corpo),
        None => erro(StatusCode::NOT_FOUND, "UF não encontrada"),
    }
}

async fn municipios_do_estado(
    State(estado): State<Estado>,
    Path(uf): Path<String>,
    pedido: HeaderMap,
) -> Response {
    let uf = uf.to_ascii_uppercase();
    {
        let dados = atual(&estado.memoria);
        let Some(snapshot) = &dados.snapshot else {
            return sem_dados();
        };
        // A sigla vira nome de arquivo: precisa existir e ter só duas letras.
        let sigla = uf.len() == 2 && uf.bytes().all(|b| b.is_ascii_uppercase());
        if !sigla || !snapshot.por_uf.contains_key(&uf) {
            return erro(StatusCode::NOT_FOUND, "UF não encontrada");
        }
    }
    let municipios = estado.municipios.clone();
    match tokio::task::spawn_blocking(move || municipios.consultar(&uf)).await {
        Ok(Resposta::Pronto(corpo)) => dado(&pedido, &corpo),
        Ok(Resposta::Coletando) => json(
            StatusCode::ACCEPTED,
            Bytes::from_static(br#"{"status":"coletando"}"#),
        ),
        Ok(Resposta::SemPedido) => erro(
            StatusCode::SERVICE_UNAVAILABLE,
            "Não foi possível pedir a coleta",
        ),
        Err(_) => erro(StatusCode::INTERNAL_SERVER_ERROR, "Erro interno"),
    }
}

fn mapa(estado: &Estado, pedido: &HeaderMap, chave: &str) -> Response {
    let dados = atual(&estado.memoria);
    if dados.snapshot.is_none() {
        return sem_dados();
    }
    match dados.geo.get(&chave.to_ascii_uppercase()) {
        Some(corpo) => dado(pedido, corpo),
        None => erro(StatusCode::NOT_FOUND, "Mapa não encontrado"),
    }
}

async fn mapa_brasil(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    mapa(&estado, &pedido, "brasil")
}

async fn mapa_uf(
    State(estado): State<Estado>,
    Path(uf): Path<String>,
    pedido: HeaderMap,
) -> Response {
    mapa(&estado, &pedido, &uf)
}

async fn previsao_das_capitais(State(estado): State<Estado>, pedido: HeaderMap) -> Response {
    let previsoes = estado.previsoes.clone();
    match tokio::task::spawn_blocking(move || previsoes.capitais()).await {
        Ok(Some(corpo)) => dado(&pedido, &corpo),
        Ok(None) => erro(
            StatusCode::NOT_FOUND,
            "Previsão das capitais ainda não disponível",
        ),
        Err(_) => erro(StatusCode::INTERNAL_SERVER_ERROR, "Erro interno"),
    }
}

async fn previsao_do_municipio(
    State(estado): State<Estado>,
    Path(id): Path<String>,
    pedido: HeaderMap,
) -> Response {
    {
        let dados = atual(&estado.memoria);
        if dados.indice.vazio() {
            return sem_dados();
        }
        // O id vira nome de arquivo: formato do contrato e cidade existente.
        if !cidades::id_valido(&id) || !dados.indice.existe(&id) {
            return erro(StatusCode::NOT_FOUND, "Município não encontrado");
        }
    }
    let previsoes = estado.previsoes.clone();
    match tokio::task::spawn_blocking(move || previsoes.cidade(&id)).await {
        Ok(RespostaPrevisao::Pronta(corpo)) => dado(&pedido, &corpo),
        Ok(RespostaPrevisao::Coletando) => json(
            StatusCode::ACCEPTED,
            Bytes::from_static(br#"{"status":"coletando"}"#),
        ),
        Ok(RespostaPrevisao::FilaCheia) => {
            let mut resposta = erro(
                StatusCode::TOO_MANY_REQUESTS,
                "Muitas previsões na fila, tente de novo em instantes",
            );
            resposta
                .headers_mut()
                .insert(header::RETRY_AFTER, HeaderValue::from_static("30"));
            resposta
        }
        Ok(RespostaPrevisao::SemPedido) => erro(
            StatusCode::SERVICE_UNAVAILABLE,
            "Não foi possível pedir a previsão",
        ),
        Err(_) => erro(StatusCode::INTERNAL_SERVER_ERROR, "Erro interno"),
    }
}

/// O `q` da consulta, já normalizado; `None` fora de 2 a 60 caracteres.
fn termo_de_busca(consulta: Option<&str>) -> Option<String> {
    let bruto = consulta?
        .split('&')
        .find_map(|par| par.strip_prefix("q="))?;
    let texto = String::from_utf8(decodificar(&bruto.replace('+', " "))).ok()?;
    let termo = cidades::normalizar(&texto);
    (2..=60).contains(&termo.chars().count()).then_some(termo)
}

async fn buscar_cidades(State(estado): State<Estado>, uri: Uri) -> Response {
    let Some(termo) = termo_de_busca(uri.query()) else {
        return erro(StatusCode::BAD_REQUEST, "Informe q com 2 a 60 caracteres");
    };
    let dados = atual(&estado.memoria);
    if dados.indice.vazio() {
        return sem_dados();
    }
    let itens: Vec<_> = dados
        .indice
        .buscar(&termo)
        .into_iter()
        .map(|c| serde_json::json!({ "id": c.id, "nome": c.nome, "uf": c.uf }))
        .collect();
    let corpo = serde_json::json!({ "itens": itens }).to_string();
    json(StatusCode::OK, corpo.into())
}

async fn rota_desconhecida() -> Response {
    erro(StatusCode::NOT_FOUND, "Rota não encontrada")
}

fn decodificar(caminho: &str) -> Vec<u8> {
    let hex = |b: u8| (b as char).to_digit(16);
    let bruto = caminho.as_bytes();
    let mut saida = Vec::with_capacity(bruto.len());
    let mut i = 0;
    while i < bruto.len() {
        if bruto[i] == b'%'
            && let Some(&[a, b]) = bruto.get(i + 1..i + 3)
            && let (Some(a), Some(b)) = (hex(a), hex(b))
        {
            saida.push((a * 16 + b) as u8);
            i += 3;
        } else {
            saida.push(bruto[i]);
            i += 1;
        }
    }
    saida
}

/// Recusa `..`, `\`, `:` e byte nulo (já decodificados) antes de qualquer rota.
async fn bloquear_traversal(pedido: Request, proximo: Next) -> Response {
    let caminho = decodificar(pedido.uri().path());
    let suspeito = caminho.iter().any(|b| matches!(b, b'\\' | b':' | 0))
        || caminho.split(|&b| b == b'/').any(|parte| parte == b"..");
    if suspeito {
        return erro(StatusCode::NOT_FOUND, "Arquivo não encontrado");
    }
    proximo.run(pedido).await
}

/// O Vite grava em `/assets` nomes como `index-DDcx2fNE.js`: hífen e 8 caracteres
/// de hash antes da extensão. Exige uma maiúscula no hash para não confundir com
/// palavras (`logo-original.svg`); na dúvida, o arquivo é apenas revalidado.
fn tem_hash(nome: &str) -> bool {
    let Some((base, _extensao)) = nome.rsplit_once('.') else {
        return false;
    };
    let base = base.as_bytes();
    let Some(corte) = base.len().checked_sub(8).filter(|&c| c >= 2) else {
        return false;
    };
    let hash = &base[corte..];
    base[corte - 1] == b'-'
        && hash
            .iter()
            .all(|&b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        && hash.iter().any(u8::is_ascii_uppercase)
}

/// Asset com hash nunca muda de conteúdo; todo o resto (o `index.html` em especial)
/// o navegador precisa revalidar, senão continua com a versão antiga do frontend.
async fn controlar_cache(pedido: Request, proximo: Next) -> Response {
    let com_hash = pedido
        .uri()
        .path()
        .strip_prefix("/assets/")
        .is_some_and(tem_hash);
    let mut resposta = proximo.run(pedido).await;
    let status = resposta.status();
    let valor = if com_hash && (status.is_success() || status == StatusCode::NOT_MODIFIED) {
        "public, max-age=31536000, immutable"
    } else {
        "no-cache"
    };
    resposta
        .headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static(valor));
    resposta
}

/// Cabeçalhos de segurança em toda resposta (API, arquivos e erros): o navegador não adivinha o tipo
/// do conteúdo, a página não pode ser embutida em outro site e o endereço não vai no `Referer`.
async fn cabecalhos_de_seguranca(pedido: Request, proximo: Next) -> Response {
    let mut resposta = proximo.run(pedido).await;
    let cabecalhos = resposta.headers_mut();
    cabecalhos.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    cabecalhos.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("DENY"));
    cabecalhos.insert(header::REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    resposta
}

fn rotas(estado: Estado, frontend: PathBuf, camadas: Router<Estado>) -> Router {
    let indice = ServeFile::new(frontend.join("index.html"));
    // Fora do fallback da SPA: asset que não existe é 404, não o `index.html`.
    let assets = ServeDir::new(frontend.join("assets")).append_index_html_on_directories(false);
    // `fallback` (e não `not_found_service`) para a SPA responder 200.
    let arquivos = ServeDir::new(frontend).fallback(indice);
    let estaticos = Router::new()
        .nest_service("/assets", assets)
        .fallback_service(arquivos)
        .layer(middleware::from_fn(controlar_cache));

    Router::new()
        .route("/api/saude", get(saude))
        .route("/api/brasil", get(brasil))
        .route("/api/alertas", get(alertas))
        .route("/api/fontes", get(fontes))
        .route("/api/estados", get(estados))
        .route("/api/estados/{uf}", get(um_estado))
        .route("/api/estados/{uf}/municipios", get(municipios_do_estado))
        .route("/api/geo/brasil", get(mapa_brasil))
        .route("/api/geo/{uf}", get(mapa_uf))
        .route("/api/previsao/capitais", get(previsao_das_capitais))
        .route("/api/municipios/{id}/previsao", get(previsao_do_municipio))
        .route("/api/cidades", get(buscar_cidades))
        .merge(camadas)
        .route("/api", any(rota_desconhecida))
        .route("/api/", any(rota_desconhecida))
        .route("/api/{*resto}", any(rota_desconhecida))
        .fallback_service(estaticos)
        .layer(middleware::from_fn(bloquear_traversal))
        .layer(middleware::from_fn(cabecalhos_de_seguranca))
        .with_state(estado)
}

async fn recarregar(memoria: Memoria, mut carregador: Carregador) {
    let mut relogio = tokio::time::interval(INTERVALO_RECARGA);
    loop {
        relogio.tick().await;
        let anterior = atual(&memoria);
        let tarefa = tokio::task::spawn_blocking(move || {
            let novo = carregador.atualizar(&anterior);
            (carregador, novo)
        });
        let Ok((devolvido, novo)) = tarefa.await else {
            eprintln!("aviso: a recarga dos dados parou");
            return;
        };
        carregador = devolvido;
        if let Some(novo) = novo {
            *memoria.write().expect("trava dos dados") = Arc::new(novo);
        }
    }
}

fn encerrar_quando_stdin_fechar() {
    std::thread::spawn(|| {
        // Erro de leitura também conta como "quem me iniciou sumiu".
        let _ = std::io::copy(&mut std::io::stdin().lock(), &mut std::io::sink());
        std::process::exit(0);
    });
}

#[tokio::main]
async fn main() -> ExitCode {
    let opcoes = match ler_opcoes() {
        Ok(o) => o,
        Err(e) => {
            eprintln!(
                "{e}
uso: servidor [--porta 8000] [--dados /app/dados]                  [--frontend /app/frontend] [--parar-com-stdin]"
            );
            return ExitCode::FAILURE;
        }
    };
    // Como PID 1 do container, sem tratar o sinal o `docker stop` esperaria 10 s.
    let mut termino = match signal(SignalKind::terminate()) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Não foi possível tratar SIGTERM: {e}");
            return ExitCode::FAILURE;
        }
    };

    // 0.0.0.0 dentro do container; quem restringe a 127.0.0.1 é o `docker run -p`.
    let endereco = SocketAddr::from((Ipv4Addr::UNSPECIFIED, opcoes.porta));
    let ouvinte = match tokio::net::TcpListener::bind(endereco).await {
        Ok(o) => o,
        Err(e) => {
            eprintln!("Não foi possível abrir a porta {}: {e}", opcoes.porta);
            return ExitCode::FAILURE;
        }
    };
    if opcoes.parar_com_stdin {
        encerrar_quando_stdin_fechar();
    }

    let municipios = Arc::new(Municipios::novo(&opcoes.dados));
    let previsoes = Arc::new(Previsoes::novo(&opcoes.dados));
    let camadas = camadas::rotas(&opcoes.dados);
    let mut carregador = Carregador::novo(opcoes.dados);
    let inicial = carregador.atualizar(&Dados::default()).unwrap_or_default();
    let memoria: Memoria = Arc::new(RwLock::new(Arc::new(inicial)));
    tokio::spawn(recarregar(memoria.clone(), carregador));
    let estado = Estado {
        memoria,
        municipios,
        previsoes,
    };

    // Sem TCP_NODELAY, cabeçalho e corpo saem em dois pacotes e o segundo espera o
    // ACK atrasado do cliente: 44 ms para entregar o `index.html`.
    let ouvinte = ouvinte.tap_io(|conexao| {
        let _ = conexao.set_nodelay(true);
    });
    let servico = axum::serve(ouvinte, rotas(estado, opcoes.frontend, camadas));
    tokio::select! {
        resultado = async { servico.await } => match resultado {
            Ok(()) => ExitCode::SUCCESS,
            Err(e) => {
                eprintln!("Erro no servidor: {e}");
                ExitCode::FAILURE
            }
        },
        _ = termino.recv() => ExitCode::SUCCESS,
    }
}
