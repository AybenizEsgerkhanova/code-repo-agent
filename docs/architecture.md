# Texniki arxitektura

## Qovluq strukturu

```
code-repo-agent/
├── src/repo_agent/
│   ├── config.py              # .env → Settings, Limits; xərc hesablaması (kodda)
│   ├── pricing.json           # model qiymətləri ($/1M token)
│   ├── tracing.py             # JSONL loglar, açar maskalama
│   ├── cli.py                 # komanda sətri interfeysi
│   ├── demo.py                # API-siz skriptləşdirilmiş demo + istinad patch-lər
│   ├── llm/
│   │   ├── base.py            # provayderdən asılı olmayan tiplər (ToolSpec, ToolCall, LLMResponse)
│   │   ├── anthropic_client.py# Claude (rəsmi Anthropic SDK)
│   │   ├── openai_compat.py   # Groq / Ollama / OpenRouter (açıq mənbəli modellər)
│   │   ├── retry.py           # eksponensial backoff + jitter + Retry-After
│   │   ├── scripted.py        # testlər üçün saxta LLM
│   │   └── factory.py         # "sonnet" / "haiku" / "qwen" → klient
│   ├── tools/
│   │   ├── sandbox.py         # Workspace: yol yoxlaması, read-only testlər, pytest sandbox, git
│   │   ├── repo_tools.py      # 6 alət
│   │   ├── specs.py           # ad + təsvir + JSON schema
│   │   ├── mcp_server.py      # FastMCP server (in-process və stdio)
│   │   └── backend.py         # MCP client backend / lokal backend, arqument validasiyası, təkrar cəhd
│   ├── agent/
│   │   ├── loop.py            # AgentSession: ReAct + evaluator dövrü (generator → canlı addımlar)
│   │   ├── budget.py          # addım/alət/token/$ limitləri, cəhd sayğacı
│   │   ├── memory.py          # qısamüddətli (trim) + uzunmüddətli (JSON) yaddaş
│   │   ├── safety.py          # injection skaneri, çıxışın hasarlanması, dil aşkarlanması
│   │   ├── approval.py        # human-in-the-loop
│   │   ├── output.py          # JSON cavab sxemi (pydantic), parse + təmir
│   │   └── render.py          # addımların/nəticənin göstərilməsi
│   ├── prompts/               # system_v1..v3.md + CHANGELOG.md
│   ├── eval/                  # tasks.json (22×2), runner, metrics, report (cədvəl + qrafik)
│   └── ui/app.py              # Gradio
├── sample_repo/               # qəsdən xətalı dslib + testlər (+ BUGS.md cavab açarı)
├── tests/                     # agentin öz pytest dəsti (mock-larla)
├── notebooks/repo_agent_colab.ipynb
├── docs/
├── logs/  eval_results/       # icra nəticələri (gitignore)
```

## Modullar arası əlaqə

```mermaid
flowchart TB
    subgraph Frontends
      CLI[cli.py] & UI[ui/app.py] & NB[Colab notebook] & EV[eval/runner.py]
    end
    Frontends --> S[agent/loop.py<br/>AgentSession.ask_iter]
    S --> L[llm/factory → LLMClient]
    L --> A[Anthropic SDK] & O[OpenAI-compatible SDK → Groq]
    S --> B[tools/backend.py]
    B -->|MCP protocol, in-memory| M[tools/mcp_server.py FastMCP]
    M --> RT[tools/repo_tools.py] --> W[tools/sandbox.py Workspace]
    W -->|subprocess, unshare -n| P[pytest]
    W -->|subprocess| GIT[git]
    S --> BU[budget] & ME[memory] & SA[safety] & OU[output] & AP[approval]
    S --> TR[tracing → logs/*.jsonl]
```

## Bir tapşırığın icra ardıcıllığı

1. `ask_iter(task)` dili aşkarlayır, büdcə və tracer yaradır, system prompt-u qurur (versiya + sessiya qeydləri: tələbə rejimi, dil, uzunmüddətli yaddaş).
2. Hər model çağırışından **əvvəl**: büdcə yoxlanılır (addım, token, $), tarixçə kontekst limitinə görə qısaldılır.
3. Model alət çağırarsa, hər çağırış üçün: alət limiti → JSON sxem validasiyası → (apply_patch üçün) tələbə rejimi, cəhd limiti və **insan təsdiqi** → MCP vasitəsilə icra → nəticə injection skanerindən keçir və hasarlanır.
4. `apply_patch`-dən sonrakı ilk `run_tests` kodda qiymətləndirilir: uğursuzluq sayı azalmayıbsa → uğursuz cəhd (maks. 3).
5. Model alətsiz cavab verəndə JSON parse olunur (bir dəfə təmir imkanı), sonra **kodda yoxlanılır**: "fixed" iddiası son patch-dən sonrakı test nəticəsi ilə müqayisə olunur; sistem tam test dəstini özü işlədir; test fayllarının hash-ı yoxlanılır; PR təsvirinə sistem tərəfindən yoxlama bölməsi əlavə olunur.
6. Nəticə `AgentResult` kimi qaytarılır və JSONL loga yazılır.

## Qısamüddətli və uzunmüddətli yaddaş

- **Qısamüddətli**: söhbət tarixçəsi sessiya boyu saxlanılır (tələbə rejimində növbəti ipucu üçün lazımdır). Təxmini token sayı `AGENT_CONTEXT_TOKEN_BUDGET`-i keçəndə ən köhnə alət çıxışları placeholder ilə əvəz olunur; mesajlar silinmir ki, `tool_use ↔ tool_result` cütləri pozulmasın.
- **Uzunmüddətli**: `logs/long_term_memory.json` — istifadəçi seçimləri (tələbə rejimi) və **yalnız testlərlə təsdiqlənmiş** düzəlişlərin tarixçəsi. Növbəti sessiyada system prompt-a "köhnə ola bilər, alətlərlə yoxla" qeydi ilə əlavə olunur. Model və ya fayl məzmunu bu yaddaşa birbaşa yaza bilmir.

## Model seçimi (tələb 9)

| Ad | Spec | Tip | Niyə |
|---|---|---|---|
| sonnet | `claude-sonnet-5-5` | kommersiya | əsas model: kod və alət istifadəsində güclü |
| haiku | `claude-haiku-5-5` | kommersiya, kiçik | ucuz/sürətli alternativ — keyfiyyət/xərc müqayisəsi |
| qwen | `groq:qwen/qwen3.6-27b` | açıq çəkili (open-weight) | açıq mənbəli tələb; Groq OpenAI-uyğun API ilə |
| gpt-oss (əlavə) | `groq:openai/gpt-oss-120b` | açıq çəkili | istəyə görə 4-cü model |

Bütün modellər eyni system prompt, eyni 6 alət (eyni JSON schema), eyni `max_tokens` və eyni limitlərlə işləyir. Temperatur təyin edilmir: cari Claude API-də bu parametr yoxdur, ona görə hamısı provayderin standart sampling-i ilə işləyir (eyni şərt). Groq-da Llama modelləri artıq enterprise statusundadır, ona görə açıq model kimi Qwen seçildi. Model adları `llm/factory.py`-də dəyişdirilə bilər; qiymətlər `pricing.json`-dadır.

## Təhlükəsizlik qatları (müdafiə dərinliyi)

1. **Prompt** — qaydalar və alət seçimi bələdçisi.
2. **Çıxışın hasarlanması** — bütün alət nəticələri `<tool_output trust="untrusted">` daxilində; skaner şübhəli təlimatları xəbərdarlıqla işarələyir.
3. **Kod qapıları** — büdcə, cəhd limiti, sxem validasiyası, tələbə rejimi, insan təsdiqi.
4. **Sandbox** — yol məhdudiyyəti, read-only testlər, shell/şəbəkə/push yoxdur, resurs limitləri, təmizlənmiş mühit.
5. **Yekun yoxlama** — iddia ↔ fakt, test hash-ları, sistem tərəfindən tam test icrası.

## Məlum məhdudiyyətlər

- `unshare` olmayan mühitlərdə (bəzi Colab/Docker konfiqurasiyaları, macOS, Windows) şəbəkə yalnız Python səviyyəsində bloklanır (socket guard); C-extension və ya alt proses bunu keçə bilər. Rejim loglarda və hesabatda göstərilir.
- Windows-da resurs limitləri (RLIMIT) tətbiq olunmur; layihə Linux (Colab) üçün nəzərdə tutulub.
- Injection skaneri evristikdir; əsas qoruma sandbox-dur.
- `search_code` regex-ləri uzunluqla məhdudlaşdırılır, amma ReDoS-a tam qorunmur (yalnız repo daxilində və timeout-suz işləyir — kiçik repolar üçün qəbul olunan risk).
- Qiymətlər dəyişə bilər: `pricing.json`-u yeniləyin.
- Performans testi zamana əsaslanır; çox yavaş maşında hədd (1 s) yenidən tənzimlənməli ola bilər (düzəldilmiş versiya ~0.05 s, xətalı versiya ~9 s).
