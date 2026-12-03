//! Previsão da semana (contrato v3.5).
//!
//! `dados/previsao/capitais.json` é entregue como está. A de cada cidade vem de
//! `dados/previsao/municipios/{id}.json`; faltando ou vencida (`valido_ate`), o servidor
//! cria `dados/pedidos/previsao/{id}.pedido`, com a fila limitada.

use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::{self, ErrorKind};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde_json::Value;

use crate::arquivos::Cache;
use crate::dados::Corpo;

/// Marcadores esperando o coletor, contados no disco.
const MAX_PENDENTES: usize = 20;
/// Um mesmo id não ganha marcador novo antes disto.
const INTERVALO_RECRIACAO: Duration = Duration::from_secs(60);
/// Previsões de cidades guardadas em memória.
const MAX_EM_MEMORIA: usize = 200;

#[derive(Clone)]
struct Previsao {
    corpo: Corpo,
    /// Segundos desde 1970; `None` conta como vencida.
    valido_ate: Option<i64>,
}

pub enum Resposta {
    Pronta(Corpo),
    Coletando,
    /// Sem arquivo e com a fila de pedidos cheia.
    FilaCheia,
    /// Sem arquivo e não foi possível gravar o pedido.
    SemPedido,
}

enum Pedido {
    /// Há marcador, ou houve um há menos de `INTERVALO_RECRIACAO`.
    Aceito,
    FilaCheia,
}

pub struct Previsoes {
    pasta: PathBuf,
    pedidos: PathBuf,
    capitais: Cache<Previsao>,
    cidades: Cache<Previsao>,
    /// Quando cada id ganhou marcador. A trava também torna "contar e criar" atômico.
    recentes: Mutex<HashMap<String, Instant>>,
}

fn interpretar(bruto: Vec<u8>) -> Result<Previsao, String> {
    let raiz: Value = serde_json::from_slice(&bruto).map_err(|e| e.to_string())?;
    if !raiz.is_object() {
        return Err("não é um objeto JSON".into());
    }
    let valido_ate = raiz["valido_ate"].as_str().and_then(instante);
    Ok(Previsao {
        corpo: Corpo::novo(bruto),
        valido_ate,
    })
}

/// ISO 8601 com fuso (`2026-11-30T20:00[:00[.5]]` + `Z`, `-03:00` ou `-0300`)
/// em segundos desde 1970. Qualquer outra coisa é `None`.
fn instante(texto: &str) -> Option<i64> {
    let b = texto.as_bytes();
    let numero = |de: usize, ate: usize| -> Option<i64> {
        let trecho = b.get(de..ate)?;
        trecho.iter().try_fold(0_i64, |n, &d| {
            d.is_ascii_digit().then(|| n * 10 + i64::from(d - b'0'))
        })
    };
    let separador = |em: usize, c: u8| (b.get(em) == Some(&c)).then_some(());

    let (ano, mes, dia) = (numero(0, 4)?, numero(5, 7)?, numero(8, 10)?);
    let (hora, minuto) = (numero(11, 13)?, numero(14, 16)?);
    separador(4, b'-')?;
    separador(7, b'-')?;
    separador(10, b'T')?;
    separador(13, b':')?;

    let mut i = 16;
    let mut segundo = 0;
    if b.get(i) == Some(&b':') {
        segundo = numero(17, 19)?;
        i = 19;
        if b.get(i) == Some(&b'.') {
            let casas = b[i + 1..].iter().take_while(|d| d.is_ascii_digit()).count();
            if casas == 0 {
                return None;
            }
            i += 1 + casas;
        }
    }

    let deslocamento = match *b.get(i)? {
        b'Z' if b.len() == i + 1 => 0,
        sinal @ (b'+' | b'-') => {
            let minutos_em = match b.len() - i {
                6 if b[i + 3] == b':' => i + 4,
                5 => i + 3,
                _ => return None,
            };
            let (h, m) = (numero(i + 1, i + 3)?, numero(minutos_em, minutos_em + 2)?);
            if h > 23 || m > 59 {
                return None;
            }
            let total = h * 3600 + m * 60;
            if sinal == b'-' { -total } else { total }
        }
        _ => return None,
    };

    let bissexto = ano % 4 == 0 && (ano % 100 != 0 || ano % 400 == 0);
    let dias_no_mes = match mes {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if bissexto => 29,
        2 => 28,
        _ => return None,
    };
    if !(1..=dias_no_mes).contains(&dia) || hora > 23 || minuto > 59 || segundo > 60 {
        return None;
    }

    // Dias desde 1970-01-01 (algoritmo "days from civil", ano começando em março).
    let a = if mes <= 2 { ano - 1 } else { ano };
    let era = a.div_euclid(400);
    let ano_da_era = a - era * 400;
    let dia_do_ano = (153 * ((mes + 9) % 12) + 2) / 5 + dia - 1;
    let dia_da_era = ano_da_era * 365 + ano_da_era / 4 - ano_da_era / 100 + dia_do_ano;
    let dias = era * 146_097 + dia_da_era - 719_468;

    Some(dias * 86_400 + hora * 3600 + minuto * 60 + segundo - deslocamento)
}

fn vencida(valido_ate: Option<i64>) -> bool {
    let agora = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64);
    valido_ate.is_none_or(|limite| agora >= limite)
}

fn pendentes(pasta: &Path) -> io::Result<usize> {
    let mut total = 0;
    for entrada in fs::read_dir(pasta)? {
        if entrada?.path().extension().is_some_and(|e| e == "pedido") {
            total += 1;
        }
    }
    Ok(total)
}

impl Previsoes {
    pub fn novo(dados: &Path) -> Self {
        Self {
            pasta: dados.join("previsao"),
            pedidos: dados.join("pedidos").join("previsao"),
            capitais: Cache::novo(1),
            cidades: Cache::novo(MAX_EM_MEMORIA),
            recentes: Mutex::default(),
        }
    }

    /// Faz E/S de disco, então deve rodar fora das threads assíncronas.
    pub fn capitais(&self) -> Option<Corpo> {
        let caminho = self.pasta.join("capitais.json");
        let lido = self.capitais.ler(&caminho, interpretar)?;
        lido.valor.map(|p| p.corpo)
    }

    /// `id` precisa ser de uma cidade existente: ele vira nome de arquivo.
    /// Faz E/S de disco, então deve rodar fora das threads assíncronas.
    pub fn cidade(&self, id: &str) -> Resposta {
        let caminho = self.pasta.join("municipios").join(format!("{id}.json"));
        let previsao = self
            .cidades
            .ler(&caminho, interpretar)
            .and_then(|lido| lido.valor);
        if let Some(p) = &previsao
            && !vencida(p.valido_ate)
        {
            return Resposta::Pronta(p.corpo.clone());
        }
        let pedido = self.pedir(id);
        if let Err(e) = &pedido {
            eprintln!("aviso: não foi possível pedir a previsão de {id} ({e})");
        }
        // Vencida ainda é entregue, com ou sem vaga na fila.
        match (previsao, pedido) {
            (Some(p), _) => Resposta::Pronta(p.corpo),
            (None, Ok(Pedido::Aceito)) => Resposta::Coletando,
            (None, Ok(Pedido::FilaCheia)) => Resposta::FilaCheia,
            (None, Err(_)) => Resposta::SemPedido,
        }
    }

    fn pedir(&self, id: &str) -> io::Result<Pedido> {
        let mut recentes = self.recentes.lock().unwrap_or_else(|e| e.into_inner());
        let marcador = self.pedidos.join(format!("{id}.pedido"));
        if marcador.try_exists()? {
            return Ok(Pedido::Aceito);
        }
        recentes.retain(|_, quando| quando.elapsed() < INTERVALO_RECRIACAO);
        if recentes.contains_key(id) {
            return Ok(Pedido::Aceito);
        }
        match fs::create_dir(&self.pedidos) {
            Err(e) if e.kind() != ErrorKind::AlreadyExists => return Err(e),
            _ => {}
        }
        if pendentes(&self.pedidos)? >= MAX_PENDENTES {
            return Ok(Pedido::FilaCheia);
        }
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(marcador)
        {
            Err(e) if e.kind() != ErrorKind::AlreadyExists => Err(e),
            _ => {
                recentes.insert(id.to_owned(), Instant::now());
                Ok(Pedido::Aceito)
            }
        }
    }
}
