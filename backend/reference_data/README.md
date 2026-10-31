# Referências de pesquisa

`research_manifest.json` contém as URLs de origem, a revisão fixa do Querido Diário, regras declarativas dos formulários de publicadores, códigos CBO selecionados e critérios de vocabulário. `it_research.json` contém expressões de publicação, cargos, sinônimos, especialidades e proveniência. `official_sources.json` contém canais, geografias IBGE, fontes de identificação e lacunas por localidade. `source_checks.json` registra verificações HTTP limitadas; não certifica extração, vínculo legal nem completude.

O inventário é **parcial**: a presença das 27 UFs e das 5.571 localidades do IBGE não significa que todos os seus diários foram identificados. Os municípios sem canal permanecem `unresolved`. Portais institucionais são identificados como tais; não são apresentados como diários. Judiciário municipal é `not_applicable`; tribunais estaduais e federais são inventariados em suas próprias esferas. A existência de um diário municipal também não comprova que ele publique atos da Câmara; entidades legislativas são mapeadas separadamente a partir dos formulários ou de evidência oficial.

As fontes incluem IBGE, CBO/MTE, diretórios da Câmara dos Deputados, CNJ, MPM, portais de órgãos e o diretório de publicadores municipais. O Querido Diário, sob licença MIT, fornece descoberta adicional com links de arquivo presos a um commit; nenhum código externo é executado. Uma entrada incorreta do diretório do MPM foi rejeitada e seu canal foi pesquisado diretamente. Alcance HTTP, descoberta do canal, capacidade do protocolo e cobertura histórica são estados diferentes.

As regras de interesse não constituem lista fechada de cargos: uma especialidade explícita de TI pode qualificar Analista, Técnico, Tecnologista, Pesquisador, Auditor, Perito, Professor ou outra família. Nomes genéricos, formação exigida e informática no conteúdo programático não comprovam cargo de TI. Sinônimos CBO ambíguos foram excluídos do pareamento automático. Concursos públicos estatutários/celetistas e autorizações continuam sujeitos à classificação por evidência; PSS e comissionados não se tornam elegíveis por conterem um termo CBO.

Para reproduzir a coleta de metadados, a partir da raiz do projeto, sem dependências adicionais:

```sh
python3 tools/fetch_reference_inputs.py --cache /tmp/dentro-reference-inputs
python3 tools/build_reference_data.py --cache /tmp/dentro-reference-inputs
```

Os scripts usam somente metadados literais dos raspadores e formulários publicados, sem importá-los. Os arquivos gerados mantêm SHA-256 dos insumos e data de geração. Links, diretórios e vocabulários exigem revisão contínua; falhas de download interrompem a reprodução em vez de preencher dados inventados.

`tools/verify_reference_sources.py --cache /tmp/dentro-reference-pages` atualiza as verificações HTTP do inventário. Esse comando pode consultar milhares de canais; deve ser usado fora do processo web. Esses scripts reproduzem os arquivos de semente; não alteram o registro operacional. Na implantação, `app.bootstrap_registry` importa esses arquivos uma única vez. Fontes, localidades, termos e política ficam no PostgreSQL; os trabalhadores de cobertura atualizam revisões no banco. Reconstruir a imagem não substitui fontes revisadas. `coverage_policy.json` contém prazos de verificação, limites e expressões para descobrir canais, sem regras específicas por entidade. As contas preservam escolhas próprias e fontes importadas apontam para o registro por `registry_id`.
