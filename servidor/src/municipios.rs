//! Municípios (e regiões do DF), coletados sob demanda.
//!
//! O servidor entrega `dados/municipios/{UF}.json` e, quando ele falta ou está velho,
//! cria o marcador vazio `dados/pedidos/{UF}.pedido` para o coletor atender.

use std::fs::OpenOptions;
use std::io::{self, ErrorKind};
use std::path::PathBuf;
use std::time::Duration;

use crate::arquivos::{Cache, json_valido};
use crate::dados::Corpo;

/// Acima desta idade o arquivo ainda é entregue, mas uma nova coleta é pedida.
const VALIDADE: Duration = Duration::from_secs(30 * 60);

pub enum Resposta {
    Pronto(Corpo),
    Coletando,
    /// Não há arquivo e não foi possível pedir a coleta.
    SemPedido,
}

pub struct Municipios {
    pasta: PathBuf,
    pedidos: PathBuf,
    cache: Cache<Corpo>,
}

impl Municipios {
    pub fn novo(dados: &std::path::Path) -> Self {
        Self {
            pasta: dados.join("municipios"),
            pedidos: dados.join("pedidos"),
            cache: Cache::novo(64), // um arquivo por UF
        }
    }

    /// `uf` precisa ser uma sigla já validada: ela vira nome de arquivo.
    /// Faz E/S de disco, então deve rodar fora das threads assíncronas.
    pub fn consultar(&self, uf: &str) -> Resposta {
        let (corpo, velho) = self.ler(uf);
        let pedido = if corpo.is_none() || velho {
            self.pedir(uf)
        } else {
            Ok(())
        };
        if let Err(e) = &pedido {
            eprintln!("aviso: não foi possível pedir a coleta de {uf} ({e})");
        }
        match corpo {
            Some(corpo) => Resposta::Pronto(corpo),
            None if pedido.is_ok() => Resposta::Coletando,
            None => Resposta::SemPedido,
        }
    }

    /// Conteúdo atual e se o arquivo passou da validade.
    fn ler(&self, uf: &str) -> (Option<Corpo>, bool) {
        let caminho = self.pasta.join(format!("{uf}.json"));
        match self.cache.ler(&caminho, json_valido) {
            Some(lido) => {
                let velho = lido
                    .modificado
                    .elapsed()
                    .is_ok_and(|idade| idade > VALIDADE);
                (lido.valor, velho)
            }
            None => (None, false),
        }
    }

    /// Cria o marcador; se já existe, o pedido já está feito.
    fn pedir(&self, uf: &str) -> io::Result<()> {
        let marcador = self.pedidos.join(format!("{uf}.pedido"));
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(marcador)
        {
            Err(e) if e.kind() != ErrorKind::AlreadyExists => Err(e),
            _ => Ok(()),
        }
    }
}
