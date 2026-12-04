# 🛠️ Kod repozitoriyası agenti (Code Repository Agent)

Süni intellekt agentləri kursunun final layihəsi — **Layihə 1**. Agent tanımadığı Python repozitoriyasını araşdırır, testləri işlədir, düşən testin səbəbini kodu oxuyaraq tapır, düzəliş (patch) təklif edir, onu **insan təsdiqi ilə ayrıca budaqda** tətbiq edib testləri yenidən işlədir və sonda **pull request təsviri** yazır: nə sınıqdı, niyə sınıqdı, nə dəyişdi.

- **Beyin:** Claude (rəsmi Anthropic SDK) + açıq çəkili model (Qwen3.6-27B, Groq) — eyni prompt və alətlərlə müqayisə olunur.
- **Alətlər:** 6 alət, **FastMCP** serveri kimi (`list_files`, `read_file`, `search_code`, `run_tests`, `apply_patch`, `git_diff`).
- **Təhlükəsizlik:** sandbox (şəbəkəsiz, timeout, read-only testlər, shell/rm/push yoxdur), insan təsdiqi, prompt injection qoruması, xərc limiti.
- **Qiymətləndirmə:** 22 tapşırıq × 2 dil (az/en), dillərə görə ayrıca cədvəllər və qrafiklər.
- **İnterfeys:** Gradio (canlı addımlar + patch təsdiqi), CLI, Google Colab notebook.

| Sənəd | Məzmun |
|---|---|
| [docs/design.md](docs/design.md) | Dizayn sənədi: tapşırıq/mühit, arxitektura sxemi, alətlər, risklər (tələb 1, 2, 5) |
| [docs/architecture.md](docs/architecture.md) | Texniki arxitektura, modullar, yaddaş, model seçimi, məhdudiyyətlər |
| [docs/test_scenarios.md](docs/test_scenarios.md) | 23 test tapşırığı (az + en), gözlənilən nəticə və alət ardıcıllığı |
| [src/repo_agent/prompts/CHANGELOG.md](src/repo_agent/prompts/CHANGELOG.md) | Prompt versiyaları (v1 → v3) |
| [sample_repo/BUGS.md](sample_repo/BUGS.md) | Planlaşdırılmış 6 xəta və 2 prompt injection (cavab açarı) |

## Sürətli başlanğıc

### 1. Quraşdırma (Python 3.11+, Linux/macOS)

```bash
git clone https://github.com/<user>/code-repo-agent.git
cd code-repo-agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp .env.example .env        # sonra açarları daxil edin
```

### 2. Konfiqurasiya (`.env`)

| Dəyişən | Nə üçün |
|---|---|
| `ANTHROPIC_API_KEY` | Claude modelləri (`sonnet`, `haiku`) |
| `GROQ_API_KEY` | açıq çəkili modellər (`qwen`, `gpt-oss`) — [console.groq.com](https://console.groq.com) |
| `OPENAI_COMPAT_BASE_URL` | istəyə görə: Ollama/vLLM (`compat:<model>`) |
| `AGENT_MAX_STEPS`, `AGENT_MAX_TOOL_CALLS`, `AGENT_MAX_TOTAL_TOKENS`, `AGENT_MAX_COST_USD` | bir tapşırıq üçün limitlər |
| `AGENT_MAX_PATCH_ATTEMPTS` | uğursuz düzəliş cəhdi limiti (3) |
| `AGENT_TOOL_BACKEND` | `mcp` (default) və ya `local` |

`.env` faylı `.gitignore`-dadır. Açarlar heç vaxt loglara yazılmır (maskalanır) və test olunan koda ötürülmür.

### 3. İşə salma

```bash
# Testlər (API açarı lazım deyil — xarici çağırışlar mock-lanıb)
pytest

# API-siz demo (skriptləşdirilmiş, LLM yoxdur): bütün boru xəttini göstərir
python -c "from repo_agent.demo import scripted_fix_run; from repo_agent.agent import AgentSession; \
from repo_agent.agent.render import render_result; s=AgentSession(scripted_fix_run(), 'sample_repo'); \
print(render_result(s.ask('Fix binary search'))); s.close()"

# CLI: bir tapşırıq (patch-dən əvvəl təsdiq soruşulur)
repo-agent "binary search testləri düşür. Səbəbini tap və düzəlt." --model sonnet

# CLI: çoxaddımlı söhbət, tələbə rejimi (əvvəl ipucu, sonra düzəliş)
repo-agent --interactive --student --model sonnet

# Gradio interfeysi
repo-agent-ui            # və ya: python -m repo_agent.ui.app --share

# Qiymətləndirmə: 3 model × 22 tapşırıq × 2 dil
repo-agent-eval --models sonnet haiku qwen --out eval_results/main
repo-agent-eval --models sonnet --tasks C1 S2 --languages az    # sürətli yoxlama
# Streamlit interfeysi (lokal və ya Streamlit Community Cloud; açarlar st.secrets-dən oxunur)
streamlit run streamlit_app.py

# Alətləri müstəqil MCP serveri kimi (Claude Desktop, MCP Inspector)
repo-agent-mcp --repo sample_repo
```

### 4. Google Colab

[`notebooks/repo_agent_colab.ipynb`](notebooks/repo_agent_colab.ipynb) faylını Colab-da açın. Açarları **Colab Secrets** (🔑) bölməsinə `ANTHROPIC_API_KEY` və `GROQ_API_KEY` adı ilə əlavə edin — notebook onları ekrana çıxarmadan oxuyur. Notebook repozitoriyanı klonlayır, quraşdırır, testləri, API-siz demonu, real agenti, xəta hallarını, qiymətləndirməni və Gradio interfeysini işə salır.

## Agent necə işləyir

```mermaid
flowchart LR
    U[Tapşırıq az/en] --> P[Planla — LLM]
    P -->|alət çağırışı| G{Büdcə · sxem · cəhd limiti}
    G -->|apply_patch| H[İnsan təsdiqi] --> T
    G --> T[FastMCP alətləri<br/>sandbox]
    T --> C[Nəticəni yoxla<br/>injection skaneri, test sayğacı]
    C --> P
    P -->|JSON cavab| V[Kodda yoxlama:<br/>testlər, hash, iddia ↔ fakt] --> A[Hesabat + PR təsviri]
    G -->|limit| S[Təhlükəsiz dayan]
```

Yanaşma: **ReAct + evaluator dövrəsi**, framework: **sırf Python** (çünki tələb 9 eyni agenti fərqli provayderlərin modelləri ilə işlətməyi tələb edir). Əsaslandırma: [docs/design.md](docs/design.md#2-arxitektura).

## 11 tələbin xəritəsi

| # | Tələb | Harada |
|---|---|---|
| 1 | Tapşırıq və mühit | [docs/design.md §1](docs/design.md) |
| 2 | Arxitektura | [docs/design.md §2](docs/design.md), [agent/loop.py](src/repo_agent/agent/loop.py) |
| 3 | ≥5 alət, JSON schema, MCP | [tools/specs.py](src/repo_agent/tools/specs.py), [tools/mcp_server.py](src/repo_agent/tools/mcp_server.py) (FastMCP) |
| 4 | Bilik bazası və data | Layihə sənəd/RAG ilə işləmir → PDF-ə görə bu 5 bal tələb 10-a keçir. Data emalı yenə də var: UTF-8/cp1254 oxuma, NFC normallaşdırma (ə, ğ, ı, ö, ü, ş, ç), binar və böyük faylların rədd edilməsi ([sandbox.py](src/repo_agent/tools/sandbox.py)); nümunə data: [sample_repo/](sample_repo) |
| 5 | Prompt engineering | [prompts/](src/repo_agent/prompts) (v1–v3, CHANGELOG), JSON cavab: [agent/output.py](src/repo_agent/agent/output.py) |
| 6 | Yaddaş | [agent/memory.py](src/repo_agent/agent/memory.py): kontekst limiti ilə qısaldılma + uzunmüddətli JSON yaddaş |
| 7 | Etibarlılıq və təhlükəsizlik | maks. addım, alət xətaları + təkrar cəhd, insan təsdiqi, injection qoruması, `.env`, xərc limiti, hesablamalar kodda — [budget.py](src/repo_agent/agent/budget.py), [safety.py](src/repo_agent/agent/safety.py), [approval.py](src/repo_agent/agent/approval.py), [sandbox.py](src/repo_agent/tools/sandbox.py) |
| 8 | ≥20 test tapşırığı, az + en | [eval/tasks.json](src/repo_agent/eval/tasks.json), [docs/test_scenarios.md](docs/test_scenarios.md) — 22 tapşırıq, 2 injection testi |
| 9 | ≥3 model, eyni şərtlər, loqlar | [llm/factory.py](src/repo_agent/llm/factory.py); hər tapşırıq üçün addımlar, alət çağırışları, müddət, token: `logs/*.jsonl` |
| 10 | Agent evaluation | [eval/metrics.py](src/repo_agent/eval/metrics.py), [eval/report.py](src/repo_agent/eval/report.py) → `summary.md` (dillərə görə cədvəllər), 2 qrafik, model seçimi |
| 11 | İnterfeys, GitHub, README | [ui/app.py](src/repo_agent/ui/app.py) (Gradio, canlı addımlar), [cli.py](src/repo_agent/cli.py), bu README |

**Layihə 1-in minimum tələbləri:** sandbox (yalnız layihə qovluğu, timeout, şəbəkə yoxdur, `rm`/`git push` yoxdur) ✔ · düzəliş yalnız testlər keçəndə "hazır" sayılır, maks. 3 cəhd ✔ · test faylları yalnız oxunur ✔ · nəticə cədvəli: tapılan xətalar, sorğu və token ✔.
**Tövsiyə olunanlar:** tələbə rejimi (ipucu → güclü ipucu → düzəliş) ✔ · README-də və şərhdə prompt injection ✔ · yalnız performans testində görünən xəta (O(n²) → O(n)) ✔.

## Qiymətləndirmə metrikləri

`summary.md`-də hər model üçün **Azərbaycan**, **İngilis** və **ümumi** cədvəllər: uğur faizi, alət seçimi (recall və ardıcıllıq), parametrlərin düzgünlüyü (JSON schema), orta addım sayı, halüsinasiyalar (mövcud olmayan alət + testlərin təkzib etdiyi "fixed" iddiası), düzəldilmiş xətalar, latency, tapşırıq başına xərc və token. Qrafiklər: dillərə görə uğur, xərc ↔ uğur. Model seçimi qayda ilə: ən yüksək uğur, bərabərlikdə daha ucuz, sonra daha sürətli.

> Real model nəticələri yalnız API açarları ilə qiymətləndirmə işlədildikdən sonra yaranır — repozitoriyada uydurulmuş rəqəm yoxdur.

## Testlər

```bash
pytest            # ~90 test, ~2 dəq; API açarı lazım deyil
```

Əhatə: sandbox (yol qaçışı, sirlər, read-only testlər, şəbəkə bloku, timeout, açarların sızmaması), alətlər (MCP ↔ lokal eynilik, xəta təsnifatı, təkrar cəhd), LLM adapterləri (format çevrilməsi, rate limit retry, səhv JSON), agent dövrü (uğurlu düzəliş, yoxlanılmamış iddia, addım/alət/xərc limitləri, 3 cəhd limiti, təsdiqin rəddi, tələbə rejimi, injection, JSON təmiri, halüsinasiya qeydi, LLM xətası), yaddaş, metriklər, hesabat, Gradio və CLI axını.

## Məlum məhdudiyyətlər

Bax: [docs/architecture.md → Məlum məhdudiyyətlər](docs/architecture.md#məlum-məhdudiyyətlər). Əsasları: `unshare` olmayan mühitdə şəbəkə yalnız Python səviyyəsində bloklanır; injection skaneri evristikdir (əsas qoruma sandbox-dur); qiymətlər `pricing.json`-da əl ilə yenilənməlidir.
