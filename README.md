# Dentro

Catálogo de concursos e espaço privado de consulta a documentos, com pesquisa e fontes configuradas por conta.

## Reformulação em andamento

A nova implementação está em [`rebuild/`](rebuild/), com bancos PostgreSQL separados
para a aplicação e o processamento. Consulte o [plano aprovado](docs/specs/dentro-rebuild/project-plan.md),
a [arquitetura](docs/specs/dentro-rebuild/architecture.md) e o
[registro de entregas e verificações](docs/specs/dentro-rebuild/delivery.md).

A [prévia local do catálogo](http://127.0.0.1:18129/) mostra a versão implantada em
iaia. No Mac, o LaunchAgent `com.dentro.catalog-preview-tunnel` abre o túnel SSH
ao iniciar a sessão e reconecta após uma interrupção. As alterações aparecem
nesse mesmo endereço depois de serem implantadas na prévia.

As verificações atuais usam ambientes isolados; a reformulação ainda não foi
implantada em produção. As seções abaixo documentam a implementação anterior,
preservada enquanto a nova versão é construída.

## Implementação anterior

O projeto usa um monorepo com serviços implantados separadamente. A estrutura e os limites de cada serviço estão em [docs/architecture.md](docs/architecture.md).

A proposta de reformulação do crawler está na [especificação de ingestão por concurso](docs/specs/concurso-ingestion-v2.md), com [testes de aceitação](docs/specs/concurso-ingestion-v2-acceptance.md) e [plano de implementação e rollback](docs/specs/concurso-ingestion-v2-rollout.md). Esses documentos descrevem trabalho proposto; sua presença não significa que a reformulação já foi implementada ou implantada.

## Configuração da pesquisa

Cada usuário informa esferas de governo, poderes, até três estados, até três cidades por estado, termos para encontrar publicações e cargos de interesse. Estados e municípios vêm do diretório oficial do IBGE; o código não contém localidades preferidas. A lotação comprovada delimita concursos federais. Autorizações podem permanecer com cargo e lotação não confirmados.

O botão **Usar termos de TI** carrega títulos, sinônimos e especialidades pesquisados na CBO/MTE e em publicações oficiais, com links e hashes das referências. O vocabulário aceita qualquer família de cargo com especialidade de TI comprovada; Analista ou Técnico isoladamente não bastam. A pesquisa aceita até 30 expressões de publicação e 500 interesses de cargos/áreas.

Em **Fontes oficiais da sua pesquisa**, o registro PostgreSQL resolve os canais para as regiões e poderes salvos e mostra seus links de origem. O usuário adiciona esses canais à conta ou cadastra outros. Fontes podem ser editadas, desativadas ou removidas. Os JSONs em `backend/reference_data` inicializam o registro uma única vez; a operação consulta o banco, sem despacho por nomes no código. Fontes importadas mantêm `registry_id` e recebem correções do registro; editar a definição manualmente cria uma configuração independente. O inventário distingue diários de portais institucionais e informa canais não identificados; URL acessível não comprova coleta completa.

As configurações ficam no banco privado e sobrevivem a reinícios e recargas. Contas existentes conservam suas regiões e podem aplicar o vocabulário e importar fontes pesquisadas para retomar a coleta. Esses valores não são inventados a partir da primeira conta.

## Organização

| Camada | Responsabilidade |
| --- | --- |
| `app/regions.py` | Validação da pesquisa e diretório de localidades |
| `app/repository.py`, `app/postgres.py` | Persistência e isolamento por usuário |
| `app/dispatcher.py`, `app/job_queue.py`, `app/worker.py` | Agendamento, fila durável e execução |
| `app/source_registry.py`, `app/coverage_worker.py` | Registro, revisões e verificação contínua |
| `collectors/registry.py`, `source_config.py` | Contrato, configuração e identidade das fontes |
| `collectors/protocols.py`, `spreadsheet.py` | Protocolos declarativos |
| `collectors/documents.py`, `document_html.py`, `transport.py` | Documentos, descoberta e transporte |
| `app/research_context.py`, `assessment.py` | Interesses explícitos e classificação por evidência |
| `app/catalog_search.py`, `publication_facts.py`, `snapshot.py` | Fatos compartilhados e seleção individual |
| `frontend/src/regional-settings.tsx`, `research-sources.tsx` | Configuração da pesquisa e dos publicadores |

Os adaptadores interpretam HTML, JSON e planilhas. URLs, parâmetros de busca, campos, paginação e limites de atos pertencem à configuração da fonte. Não existe despacho por cidade, banca ou órgão. Um protocolo incompatível precisa de configuração ou suporte adicional; o sistema não afirma compreender qualquer API automaticamente. Consulte `backend/collectors/README.md` para o contrato.

Fontes e pesquisas idênticas podem compartilhar trabalho. Pesquisas diferentes recebem identidades distintas, mesmo usando a mesma URL, para não misturar termos ou cursores. A identidade pública de uma publicação independe do usuário que a encontrou. Evidências de cargos e lotações podem ser combinadas somente quando identificam os mesmos bytes do edital; documentos alterados não herdam cargos antigos automaticamente. O catálogo individual verifica regiões, poderes e cargos de interesse.

## Coleta e evidências

O crawler consulta fontes cadastradas e segue links públicos observados para atos, instituições, organizadoras e PDFs. Não constrói URLs de bancas por suposição. Downloads usam HTTPS verificado, recusam destinos privados e têm limites de tamanho. Arquivos originais, SHA-256, URL, página, data e origem dos links ficam preservados em armazenamento privado.

PDFs com texto são extraídos com `pdftotext -layout` ou `pypdf`; páginas digitalizadas usam Tesseract em português e inglês, com tentativas de segmentação alternativas quando a leitura é fraca. A extração não corta silenciosamente documentos na página 1.000. A classificação exige evidências de concurso, cargo, vínculo e escopo. Documentos ausentes, limites de ato incertos e contradições mantêm registros em revisão. Termos de cargos são tratados como texto literal. Uma preferência individual sem correspondência não invalida fatos comprovados para outra conta.

O agendador grava trabalhos no PostgreSQL; contêineres separados executam lotes limitados com duas tarefas simultâneas de coleta por padrão. Fontes concluídas são verificadas diariamente; pendências retomam em rodadas menores e falhas têm nova tentativa. **Buscar atualizações** grava uma solicitação persistente. A interface preserva filtros e detalhes durante atualizações; não há recarga periódica da página.

Fontes com `config.backfill: true` podem percorrer a janela de cinco anos em intervalos retomáveis, desde que o protocolo configurado aceite datas. A ampliação preserva períodos já concluídos e acrescenta o intervalo mais antigo. A janela é contada da publicação original; retificações e novas consultas não reiniciam o prazo. Progresso parcial não representa cobertura histórica concluída.

As fases são **Autorizado**, **Edital publicado**, **Inscrições abertas**, **Inscrições encerradas** e **Concurso finalizado**. Finalização exige homologação oficial. Concursos com inscrições encerradas ou finalizados conservam documentos e chatbot, mas não permitem análise com perfil ou exploração histórica pessoal. Não há planejamento automático de estudos nesta versão.

## Infraestrutura e operação

O fluxo de descoberta oficial, retomada de páginas, seleção por conta e fallback
para portais JavaScript está descrito em [docs/official-source-discovery.md](docs/official-source-discovery.md).
Navegação legível permite iniciar a descoberta; não comprova extração dos editais
nem cobertura nacional completa.

O Compose mantém PostgreSQL, inicialização do registro, agendador e trabalhadores separados de coleta, cobertura, descoberta e validação no bare metal. O agendador não consulta publicadores. A API aceita pedidos de atualização e histórico com HTTP 202; a coleta acontece nos trabalhadores. Nenhuma dependência Redis foi adicionada.

`registry-init` importa fontes, localidades, vocabulário e política de cobertura em uma transação; depois inicializa a política de descoberta e seus alvos de pesquisa, sem substituir revisões existentes. Reinícios ignoram os arquivos quando a base já está inicializada. `--merge-seed` permite acrescentar referências explicitamente, sem substituir fontes revisadas nem vocabulários existentes. Correções operacionais pertencem ao banco e sobrevivem à troca da imagem.

A fila usa `FOR UPDATE SKIP LOCKED`, chaves de deduplicação, concessões de 120 segundos e renovação durante a execução. Resultados exigem uma concessão válida na mesma transação da gravação. Uma interrupção permite retomada após expiração; a execução é pelo menos uma vez, não exatamente uma vez. Falhas recebem até cinco tentativas com espera crescente. Trabalhos esgotados ficam `dead`; `GET /api/admin/jobs` mostra estado e tentativas, e `POST /api/admin/jobs/{id}/retry` permite retomada administrativa. Cursores da coleta continuam persistidos separadamente.

O trabalhador de cobertura verifica endpoints existentes e arquiva evidências; links observados viram candidatos pendentes. Ele não certifica extração nem atribui autoridade automaticamente. O novo trabalhador de descoberta pesquisa localidades sem canal conhecido usando provedores configurados e navegação limitada em sites observados. O trabalhador de validação testa PDFs publicados e propõe configurações de coleta; amostras legíveis não comprovam cobertura histórica completa. `GET /api/admin/registry/pending` lista candidatos. `PUT /api/admin/registry/{id}` recebe `{expected_revision, entry}` para corrigir metadados ou aprovar explicitamente `authority_status: "approved"`, sempre com proveniência pública. A definição do protocolo precisa corresponder à geografia e ao poder revisados. Candidatos pendentes não entram no catálogo de fontes nem na fila de verificação.

`DENTRO_COLLECTION_CONCURRENCY` configura de uma a oito tarefas por contêiner. Outros contêineres de coleta podem compartilhar a mesma fila e o volume privado. PostgreSQL não publica portas no Compose. Backups precisam incluir o dump do banco e o volume `app_data`, que contém documentos e evidências; uma cópia no mesmo NVMe não protege contra perda do disco.

A implantação atual conserva a API no bare metal. A separação futura coloca a interface no Cloudflare Pages e a API na Oracle, com acesso privado ao PostgreSQL e aos documentos; esse transporte entre hosts ainda não foi implantado. Não exponha a porta do banco à Internet para realizar essa separação.

## Revisar fontes pela interface

Entre como administrador e abra **Administração → Confirmar publicadores oficiais**. Use **Conferir evidências** para consultar o canal, o portal que o indicou e os arquivos preservados. Corrija instituição, esfera, poder e localização; informe o link que comprova a publicação oficial e descreva o que verificou. Confirme a fonte ou rejeite-a com uma justificativa.

A confirmação identifica o publicador; não corrige o leitor. O bloco **Leitura pelo crawler · Responsabilidade da engenharia** mostra amostras, arquivos e falhas técnicas separadamente. Uma fonte confirmada só oferece coleta quando tem uma configuração disponível. **Solicitar novo teste de leitura** envia trabalho para o servidor; **Atualizar lista** consulta o resultado sem recarregar a página. As escolhas da pesquisa pessoal permanecem preservadas.

O leitor reconhece PDFs observados em campos ocultos, recursos embutidos, parâmetros de URL e links de download. Manuais não comprovam edições do diário. Resultados do leitor anterior são novamente verificados. Digitalizações passam por OCR; sites inacessíveis ou interfaces sem suporte continuam mostrando o motivo técnico, sem exigir que o administrador edite JSON.

## Extração e busca em CPU

O fluxo progressivo separa coleta, extração, validação e catalogação, conserva os originais e registra páginas e verificações no PostgreSQL. Downloads de documentos vinculados, leitura visual, indexação e cálculo de métricas têm trabalhadores separados; a catalogação usa a fila de publicação. As transições persistidas incluem seus próximos trabalhos na mesma transação. Limites de armazenamento pausam novos downloads sem interromper a extração. Estados, retenção e diagnóstico estão em [docs/progressive-documents.md](docs/progressive-documents.md).

`extraction-worker` continua a leitura de PDFs oficiais arquivados sem depender de consultas ao chatbot. `extraction_documents` registra páginas legíveis, páginas ainda não recuperadas e estado por arquivo; a fila conserva tentativas e falhas. A varredura de arquivos antigos avança por um cursor PostgreSQL persistente. Editais e atos com data comprovadamente fora da janela de cinco anos ficam fora dessa fila; pesquisas históricas solicitadas pelo fluxo de assinatura podem reativá-los. Atos isolados e seleções de páginas não são expandidos para o diário inteiro. O chatbot lê somente texto já armazenado. Depois da recuperação completa, o trabalhador reclassifica a evidência original, preservando sua data, e atualiza o catálogo.

A imagem opcional de documentos acrescenta Docling 2.145.0 para recuperar tabelas, ordem de leitura e coordenadas. Cada execução processa oito páginas por padrão e salva um cache por página; retomadas reutilizam o trabalho anterior. A estrutura completa fica em `app_data/layout-cache`; o cache de consulta conserva texto, referências e resumo da estrutura. O modo básico tem limite de dois núcleos e 4 GiB, sem GPU. O arquivo `deploy/document-gpu.override.yaml` habilita dois trabalhadores GPU e dois CPU, cada um com até três núcleos, além de quatro tarefas simultâneas de coleta. A coordenação permite extração em GPUs distintas e mantém acesso exclusivo para inferência. Medições e limites estão em `docs/document-processing.md`.

`semantic-search` usa o mesmo ambiente de dependências e um modelo E5 multilíngue fixado por revisão, com um núcleo e 2 GiB. Vetores de trechos ficam em `passage_embeddings`, associados ao hash do texto e à revisão do modelo. A busca combina palavras e similaridade apenas entre trechos dos documentos autorizados para a consulta. O serviço não retorna texto de outros documentos. Indexação tem trabalhos separados; indisponibilidade desse serviço mantém a busca por termos funcionando. Os pesos de extração e busca somam aproximadamente 1,19 GB e ficam em `extraction_models`; inicialização permite download, execução normal usa arquivos locais.

Para habilitar essa imagem, construa primeiro a imagem normal da aplicação e depois:

```sh
docker build -f deploy/document-worker.Dockerfile --build-arg DENTRO_BASE_IMAGE=dentro-runtime:local -t dentro-documents:local .
```

Configure `DENTRO_EXTRACTION_IMAGE=dentro-documents:local`, `DENTRO_PDF_LAYOUT=1` e `DENTRO_SEMANTIC_URL=http://semantic-search:8002` no ambiente do Compose. Execute `docker compose --profile layout up -d`; `document-model-init` prepara os modelos antes dos serviços que dependem deles. A API de busca semântica não publica porta no host.

O painel de cobertura mostra períodos consultados, paginação, downloads pendentes e progresso da extração e da indexação. Esses indicadores descrevem trabalho observado: não comprovam que todas as edições existentes foram descobertas. Respostas do assistente incluem os trechos citados para conferência; citações não equivalem a validação automática de cada interpretação.

## Executar

Requisitos: Docker com Compose, Node.js e npm. Configure no ambiente ou em `.env`: `POSTGRES_PASSWORD`, `DATABASE_URL`, `DENTRO_BOOTSTRAP_PASSWORD`, `DENTRO_ALLOWED_ORIGINS` e `DENTRO_SECURE_COOKIE`. A senha de bootstrap cria o administrador somente se ele ainda não existir. A API escuta em loopback; os volumes conservam os dados.

```sh
docker compose up --build
```

Em outro terminal, dentro de `frontend`:

```sh
npm ci
DENTRO_DEV_BACKEND=http://127.0.0.1:8000 npm run dev
```

Abra `http://127.0.0.1:5179/`. Para HTTP local, a origem permitida deve corresponder à interface e `DENTRO_SECURE_COOKIE=0`. O assistente requer servidor Ollama e modelo configurados por `DENTRO_OLLAMA_URL` e `DENTRO_OLLAMA_MODEL`.

Se a API estiver no servidor remoto, o frontend local depende de um túnel SSH. No macOS, instale o serviço de reconexão usando seu destino SSH e a porta da API no servidor:

```sh
python3 tools/install_dev_tunnel.py --host usuario@servidor --remote-port 18735
```

O serviço usa sua chave SSH existente, mantém a porta local `127.0.0.1:18735` e reinicia a conexão quando ela cai. Ele inicia na sessão do usuário do macOS; não mantém conectividade enquanto o Mac está desligado ou suspenso. Registros ficam em `~/Library/Logs/Dentro/`. Para outra porta local, informe `--local-port` e configure `DENTRO_DEV_BACKEND` no Vite. Para desativar: `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.dentro.dev-api-tunnel.plist`.

## Dados existentes e verificação

Faça backup antes de atualizar uma instalação. `python -m app.migrate_research` normaliza abreviações antigas de jurisdição usando somente estados e municípios já salvos pelas contas. Conserva IDs e histórico, recusa inferências ambíguas e pode ser repetido sem duplicar alterações. Não cadastra fontes nem altera perfis privados. Não é necessário reclassificar todo o arquivo sem os interesses que deram origem às coletas.

`app/migrate_sqlite.py` conserva usuários, fontes, preferências, documentos e cursores ao copiar uma base SQLite para um PostgreSQL vazio. Arquivos privados precisam ser copiados separadamente.

```sh
PYTHONPATH=backend python -m unittest discover -s backend/tests -v
PYTHONPATH=backend python -m unittest discover -s tests -v
```

Testes de PostgreSQL usam uma base separada em `DENTRO_TEST_DATABASE_URL`. Dentro de `frontend`, execute `npm test`, `npm run build` e `npx tsc --noEmit`. Instituições reais nos testes são entradas históricas de regressão, não fontes ativas do produto.
