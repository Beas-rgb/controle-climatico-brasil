# Compila e roda na mesma versão do Debian (bookworm) para a glibc bater.
FROM rust:1-slim-bookworm AS compilacao
WORKDIR /src

# Camada de cache: compila só as dependências, com um main vazio
# (os `use` evitam o aviso de dependência sem uso nesta etapa).
COPY Cargo.toml Cargo.lock ./
# Opcional, para máquinas com pouca memória: --build-arg CARGO_BUILD_JOBS=1
ARG CARGO_BUILD_JOBS
RUN mkdir src && echo 'use axum as _; use flate2 as _; use serde as _; use serde_json as _; use tokio as _; use tower_http as _; fn main() {}' > src/main.rs     && cargo build --release --locked     && rm -rf src

COPY src ./src
# O touch garante que o cargo veja o código real como mais novo que o main vazio.
RUN touch src/main.rs && cargo build --release --locked

FROM debian:bookworm-slim
COPY --from=compilacao /src/target/release/servidor /usr/local/bin/servidor
USER nobody
EXPOSE 8000
ENTRYPOINT ["servidor"]
