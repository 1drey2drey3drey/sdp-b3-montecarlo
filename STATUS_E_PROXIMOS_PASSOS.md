# Estado Atual do Projeto e Próximos Passos (Handoff da Equipe)

**Disciplina:** Sistemas Distribuídos e Paralelos · CESUPA · 2026.2 · Prof. Fábio Araújo  
**Tema registrado no Classroom:** **Tema D — Simulação de investimentos (Monte Carlo com cotações históricas públicas da B3)**  
**Equipe:** Andrey Garcia, Igor Cecim e Kayury Carneiro  
**Última atualização:** 06/12/2026

> **Para Igor e Kayury:** Todo o código dos serviços, o motor paralelo de Monte Carlo, os dados reais da B3, os scripts de automação AWS CLI, os testes automatizados, os diagramas em alta resolução e a base do documento de arquitetura **já estão 100% prontos e validados localmente**.  
> O que falta agora é **executar na AWS Academy Learner Lab**, coletar os **tempos reais** (benchmark 1 vs 2 instâncias e teste de falha), gerar o **link da AWS Pricing Calculator**, fechar o **PDF (≤ 8 páginas)** e **ensaiar os 10 minutos**.

---

## 1. O que JÁ está 100% pronto e validado

| Componente | Arquivos | Status | Validação feita |
| :--- | :--- | :---: | :--- |
| **Base histórica real da B3** | `dados/b3_cotacoes.csv`, `dados/coletar_b3.py` | Pronto | 248 pregões reais coletados (`PETR4`, `VALE3`, `ITUB4`, `BBDC4`, `BBAS3`, `ABEV3`, `WEGE3`, `B3SA3`) |
| **Serviço de Entrada (FastAPI)** | `servico-entrada/app.py`, `db.py`, `queue_client.py`, `agregador.py` | Pronto | Idempotência atômica (`Idempotency-Key` + `TransactWriteItems`), retry automático de `TransactionConflict` concorrente, leitura forte (`ConsistentRead=True`) vs eventual (`gsi-ranking`), teto de 150k cenários/lote (`422`), `503` limpo se SQS falhar |
| **Serviço de Trabalho (Worker SQS)** | `servico-trabalho/worker.py`, `monte_carlo.py` | Pronto | Monte Carlo correlacionado (Cholesky), `ProcessPoolExecutor`, baixo uso de RAM (<150 MB p/ `t3.micro`), `OPENBLAS_NUM_THREADS=1`, seed determinística `sha256`, recuperação de crash entre S3 e callback, callback `PUT` com `timeout=5 s` e 4× backoff exponencial, `delete_message` só no fim |
| **Cliente CLI & Benchmark R2** | `cliente/cli.py`, `cliente/benchmark.py` | Pronto | Comandos `saude`, `enviar`, `testar-idempotencia`, `consultar`, `ranking`, `teste-falha` (com barra de progresso e cronômetro do Slide 19) e `benchmark.py` |
| **Automação AWS CLI (R6 / R8)** | `infra/implantar.sh`, `status.sh`, `remover.sh`, `userdata-entrada.sh`, `userdata-trabalho.sh`, `config.env.example` | Pronto | Idempotente, compatível com Git Bash/WSL (`MSYS_NO_PATHCONV=1`, `LF`), `LabInstanceProfile`, SSH restrito ao IPv4 `/32` da equipe, wrapper `run-*.sh` com `exec` para sempre carregar `runtime.env` atualizado, DLQ no `status.sh`, limpeza completa no `remover.sh` |
| **Diagramas 300 DPI** | `docs/diagrama-arquitetura.png`, `docs/diagrama-fluxo-falha.png`, `docs/gerar_diagramas.py` | Pronto | Gerados e revisados visualmente (sem sobreposições), prontos para o PDF e a apresentação |
| **Base do Documento e Roteiro** | `docs/documento-arquitetura.md`, `docs/roteiro-apresentacao.md`, `README.md` | Base pronta | Todas as 9 seções do PDF e roteiro cronometrado dos 10 min estruturados; faltam apenas os números reais da AWS + link da calculadora |
| **Testes e Auditoria Local** | `tests/test_sistema.py` | 100% verde | `7/7` testes `pytest` passando, smoke test HTTP real (`uvicorn` + `cli.py`), `py_compile` OK, `bash -n` OK em 5/5 `.sh`, tarballs sem `__pycache__`, auditoria R8 com **0 credenciais** |

---

## 2. O que FALTA fazer (em ordem exata)

### Etapa A — Preparar ambiente local (quem for rodar na AWS)
- [ ] Clonar este repositório privado.
- [ ] Garantir **Python 3.10+**, **Git Bash** (ou **WSL Ubuntu** no Windows) e **AWS CLI v2** instalada (`aws --version`).
- [ ] Instalar dependências do cliente:
  ```bash
  py -m pip install -r cliente/requirements.txt
  ```
- [ ] Iniciar uma sessão no **AWS Academy Learner Lab**, clicar em **AWS Details -> AWS CLI -> Show** e colar as credenciais temporárias em `~/.aws/credentials` (**NUNCA** salvar dentro da pasta do projeto!).
- [ ] Confirmar acesso na região `us-east-1`:
  ```bash
  aws sts get-caller-identity
  ```

---

### Etapa B — 1º Deploy real e validação ponta a ponta na AWS (R6, R8)
- [ ] No **Git Bash** ou **WSL**, a partir da raiz do projeto, subir toda a infraestrutura:
  ```bash
  chmod +x infra/*.sh
  ./infra/implantar.sh
  ```
- [ ] Aguardar ~60–90 s (bootstrap inicial do `user-data` nas 4 EC2s `t3.micro`) e checar:
  ```bash
  ./infra/status.sh
  ```
  Confirmar:
  - 2 instâncias `sdp-b3-entrada-a` (`us-east-1a`) e `sdp-b3-entrada-b` (`us-east-1b`) com estado **`healthy`** no Target Group do ALB.
  - 2 instâncias `sdp-b3-trabalho-a` (`us-east-1a`) e `sdp-b3-trabalho-b` (`us-east-1b`) em estado **`running`**.
  - `Mensagens na DLQ: 0`.
- [ ] Anotar a `URL do ALB` (`http://sdp-b3-alb-xxxx.us-east-1.elb.amazonaws.com`) e validar os endpoints ao vivo:
  ```bash
  py cliente/cli.py saude --url http://<URL_ALB> --vezes 4
  py cliente/cli.py testar-idempotencia --url http://<URL_ALB> --aguardar
  py cliente/cli.py ranking --url http://<URL_ALB>
  ```
  *(Se alterarem qualquer código Python durante os testes, basta rodar `./infra/implantar.sh --recriar` para atualizar as EC2s.)*

---

### Etapa C — Coletar as medições reais obrigatórias na AWS (R2 e R5)

> Estes números reais **precisam** entrar na **Seção 6** de `docs/documento-arquitetura.md` antes de gerar o PDF!

#### C.1. Benchmark R2 — 1 instância vs 2 instâncias (1.000.000 cenários)
- [ ] Parar temporariamente 1 worker (`TRABALHO_B` exibido no `./infra/status.sh`):
  ```bash
  aws ec2 stop-instances --instance-ids <ID_TRABALHO_B>
  aws ec2 wait instance-stopped --instance-ids <ID_TRABALHO_B>
  py cliente/benchmark.py --url http://<URL_ALB> --rotulo "1 instancia"
  ```
  **Anotar o tempo total com 1 instância.**
- [ ] Religar o 2º worker e repetir a mesma carga:
  ```bash
  ./infra/implantar.sh
  # aguardar ~30s para o systemd do worker religado subir
  py cliente/benchmark.py --url http://<URL_ALB> --rotulo "2 instancias"
  ```
  **Anotar o tempo total com 2 instâncias e calcular o Speedup (`tempo_1 / tempo_2`).**
- [ ] **Checagem crítica do teste de falha:** confirmar se o tempo com 2 instâncias é **≥ 30 segundos**. Se for menor que 30 s na `t3.micro`, usar `--cenarios 1500000 --lotes 30` no teste de falha (zero mudança no código).

#### C.2. Teste Real de Falha (R5 · Slide 19)
- [ ] Com os 2 workers `running`, executar no Terminal 1:
  ```bash
  py cliente/cli.py teste-falha --url http://<URL_ALB> --cenarios 1000000 --lotes 20
  ```
- [ ] Assim que os primeiros lotes aparecerem em andamento (~8–12 s após o envio, por volta de `3/20` a `6/20`), executar no Terminal 2 o comando sugerido na tela:
  ```bash
  aws ec2 terminate-instances --instance-ids <ID_TRABALHO_A>
  ```
  e pressionar **ENTER** imediatamente no Terminal 1 para marcar o **Horário da falha**.
- [ ] Aguardar a outra instância concluir `20/20` (`1.000.000` cenários exatos, `0` perdidos, `0` duplicados) e anotar a tabela impressa no final:
  - Horário do envio
  - Horário da falha
  - Horário da conclusão
  - Tempo de recuperação (`conclusão - falha`)

#### C.3. Limpeza obrigatória após a sessão de testes (créditos do Learner Lab!)
- [ ] Sempre que terminarem de testar na AWS, rodar:
  ```bash
  ./infra/remover.sh
  ```
  *(Aguardar ~60 s caso precisem rodar `./infra/implantar.sh` novamente logo em seguida, devido ao cooldown de recriação de fila SQS.)*

---

### Etapa D — Estimativa oficial na AWS Pricing Calculator (R7)
- [ ] Acessar https://calculator.aws/ -> **Create estimate** -> Região **`US East (N. Virginia) us-east-1`**, `730 horas/mês`:
  1. **Amazon EC2:** `4` instâncias `t3.micro`, Linux, On-Demand, `730 h/mês`.
  2. **Application Load Balancer:** `1` ALB, `1` LCU média.
  3. **Amazon DynamoDB:** On-Demand, `1 GB` de armazenamento, ~`1 milhão` de leituras e escritas/mês.
  4. **Amazon S3:** Standard, `5 GB`, ~`10.000` PUT/GET.
  5. **Amazon SQS:** Standard, até `1 milhão` de requisições/mês (Free Tier).
- [ ] Clicar em **Save and share**, gerar o **link público salvo** e conferir os valores exatos em dólares.

---

### Etapa E — Fechar o Documento de Arquitetura em PDF (≤ 8 páginas)
- [ ] Abrir `docs/documento-arquitetura.md` e preencher os únicos campos pendentes marcados com `[PREENCHER ...]`:
  1. **Seção 6:** tabela do benchmark R2 (1 instância vs 2 instâncias + speedup) e tabela dos horários reais do teste de falha R5.
  2. **Seção 7:** link salvo da AWS Pricing Calculator e valores exatos da estimativa oficial.
- [ ] Revisar o texto entre os três integrantes (regra da Seção 8: decisões e texto são da equipe).
- [ ] Exportar para **PDF** garantindo:
  - Diagrama `docs/diagrama-arquitetura.png` nítido na Seção 2.
  - **Máximo de 8 páginas** (obrigatório na Seção 5.2).

---

### Etapa F — Ensaio Cronometrado (10 min), Arguição e Entrega no Classroom
- [ ] Enviar **link do repositório Git + PDF** no Google Classroom **antes** do horário da apresentação (lembrar de tornar o repo acessível para o professor avaliar o código, ou adicionar o professor conforme orientação dele).
- [ ] Ensaiar os **10 minutos** na ordem obrigatória seguindo `docs/roteiro-apresentacao.md`:
  - **Andrey Garcia (~3 min):** 1. Implantação (`1 min`) + 2. Arquitetura (`2 min`)
  - **Igor Cecim (~3,5 min):** 3. Comunicação (`2 min`) + 4. Dados (`1,5 min`)
  - **Kayury Carneiro (~3,5 min):** 5. Falha (`2,5 min`) + 6. Custo (`1 min`)
- [ ] Fazer **simulado de arguição cruzada** entre os três (1 das 2 perguntas individuais de cada aluno é sobre uma parte apresentada por outro colega — usar as perguntas de `docs/roteiro-apresentacao.md`).
- [ ] No dia da apresentação: iniciar sessão nova no Learner Lab e rodar `./infra/implantar.sh` **15 minutos antes**; após apresentar, rodar `./infra/remover.sh`.

---

## 3. Regras de Ouro para Trabalhar no Repositório

1. **NUNCA versionar credenciais** (`.env`, `*.pem`, `~/.aws/credentials`, chaves `AKIA...`/`ASIA...`) -> penalidade direta de **`-0,3`** na nota da equipe (R8).
2. **Rodar testes após qualquer mudança no código:**
   ```bash
   .\.venv\Scripts\pytest -v
   ```
3. **Manter quebras de linha `LF` nos scripts `.sh`** (`.gitattributes` já força isso automaticamente).
4. **Não editar recursos manualmente no console da AWS:** qualquer ajuste de infra deve ser feito em `infra/implantar.sh` (criar recurso à mão zera o item de implantação de `0,2`).
5. **Sempre rodar `./infra/remover.sh`** ao encerrar cada sessão de testes para não gastar os créditos do Learner Lab.
