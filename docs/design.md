# Dizayn sənədi — Kod repozitoriyası agenti (Layihə 1)

> 1-ci həftənin təhvili: tələb 1 (tapşırıq və mühit), tələb 2 (arxitektura), tələb 5 (prompt engineering), alətlərin siyahısı və risklər.

## 1. Tapşırığın və mühitin təyini

**Problem.** Kompüter elmləri tələbəsi və ya yeni işə başlayan proqramçı tanımadığı kod bazasında saatlarla xəta axtarır: testlər düşür, xəta mesajı aydın deyil, hansı faylda nə olduğunu bilmir, kod rəyi üçün kimsə tapılmır.

**Hədəf istifadəçi.** Python bilən, amma bu repozitoriyanı tanımayan tələbə / junior developer.

**Agentin məqsədi (goal).** Düşən testin səbəbini kodu oxuyaraq tapmaq, minimal düzəliş (patch) təklif etmək, onu ayrıca budaqda tətbiq edib testlərlə yoxlamaq və sonda PR təsviri yazmaq: *nə sınıqdı, niyə sınıqdı, nə dəyişdi, necə yoxlanıldı*.

**Uğur meyarı.**
- Xəta yalnız son düzəlişdən sonra işlədilən testlər keçəndə "düzəldi" sayılır (kodda yoxlanılır, modelin sözünə inanılmır).
- Hər tapşırıq üçün maksimum 3 uğursuz düzəliş cəhdi.
- Test faylları dəyişməz qalır (SHA-256 ilə yoxlanılır).
- Qiymətləndirmə: neçə xəta tapıldı, neçə sorğu və token sərf olundu.

**Mühit.** Agent `sample_repo`-nun sandbox nüsxəsi üzərində işləyir (müvəqqəti qovluq, öz git repozitoriyası ilə). Əsl qovluq heç vaxt dəyişmir.

| Resurs | Giriş | Qeyd |
|---|---|---|
| Fayllar (repo daxilində) | oxuma | `.git`, `.env`, açarlar bağlıdır; repo xaricinə çıxış yoxdur |
| Mənbə kodu | yazma — yalnız `apply_patch` ilə | `agent/fix` budağına commit, insan təsdiqi ilə |
| Test faylları, pytest konfiqurasiyası | yalnız oxuma | chmod 0444 + patch filtri + hash yoxlaması |
| pytest | icra | timeout, CPU/RAM limiti, şəbəkəsiz (Linux network namespace), API açarı olmayan mühit |
| Şəbəkə, shell, `rm`, `git push`, pip | **yoxdur** | belə alət ümumiyyətlə mövcud deyil |

## 2. Arxitektura

Yanaşma: **ReAct + qiymətləndirici dövrə (evaluator loop)**. Framework: **sırf Python ilə öz dövrümüz** + **FastMCP** (alətlər MCP serveri kimi).

```mermaid
flowchart LR
    U[İstifadəçi<br/>CLI · Gradio · Colab] -->|tapşırıq az/en| R[Qəbul et<br/>dil aşkarlanması, sessiya qeydləri]
    R --> P[Planla<br/>LLM: system prompt v3 + tarixçə]
    P -->|tool_use| G{Təhlükəsizlik qapısı<br/>büdcə · sxem · tələbə rejimi · cəhd limiti}
    G -->|apply_patch| H[İnsan təsdiqi]
    H --> T
    G -->|digər alətlər| T[FastMCP client → server<br/>6 alət, sandbox]
    T --> C[Nəticəni yoxla<br/>injection skaneri · test sayğacı · cəhd sayı]
    C --> P
    P -->|son cavab JSON| V[Kodda yoxlama<br/>testlər, hash, iddia ↔ fakt]
    V --> A[Cavab ver<br/>hesabat + PR təsviri]
    G -->|limit aşıldı| S[Təhlükəsiz dayan<br/>istifadəçiyə bildir]
```

**Niyə bu seçim?**
- *ReAct*: debugging addım-addım kəşfdir — növbəti addım əvvəlki alətin nəticəsindən asılıdır (hansı test düşdü → hansı faylı oxumalı). Plan-and-execute burada erkən planı tez-tez atmalı olardı.
- *Evaluator loop*: PDF tələb edir ki, düzəliş testlərlə yoxlansın və maksimum 3 cəhd olsun. Bunu modelə yox, koda tapşırdıq: hər `apply_patch`-dən sonra gələn `run_tests` nəticəsi kodda müqayisə olunur.
- *Öz dövrümüz (framework yox)*: tələb 9 eyni agenti 3 fərqli modellə (Claude + açıq mənbəli) işlətməyi tələb edir. Claude Agent SDK yalnız Claude ilə işləyir; LangGraph/CrewAI isə bu ölçüdə layihə üçün lazımsız mürəkkəblikdir. Öz dövrümüz ~300 sətirdir, hər addımı loqlayır və provayderdən asılı deyil.
- *FastMCP*: alətlər standart MCP serveridir (`python -m repo_agent.tools.mcp_server --repo sample_repo` ilə Claude Desktop / MCP Inspector-a da qoşula bilər). Agent daxildə FastMCP in-memory client ilə real `list_tools` / `call_tool` çağırışları edir.

**Modullar:** `llm/` (provayder adapterləri), `tools/` (sandbox, alətlər, MCP server, backend), `agent/` (dövr, büdcə, yaddaş, təhlükəsizlik, təsdiq, çıxış sxemi), `prompts/` (versiyalı), `eval/` (test dəsti, metriklər, hesabat), `ui/` (Gradio), `cli.py`. Ətraflı: [architecture.md](architecture.md).

## 3. Alətlər

| Alət | Parametrlər (JSON schema) | Nə edir | Risk səviyyəsi |
|---|---|---|---|
| `list_files` | `path?` | faylları siyahılayır, testləri `[read-only]` işarələyir | aşağı |
| `read_file` | `path`, `start_line?`, `end_line?` | sətir nömrəli oxuma, UTF-8/cp1254, NFC, binar fayl rədd | aşağı (injection mənbəyi) |
| `search_code` | `pattern`, `path?`, `regex?` | sətir-sətir axtarış (maks. 80 nəticə) | aşağı |
| `run_tests` | `path?`, `keyword?` | pytest sandbox-da: timeout, şəbəkəsiz, limitli | **yüksək** — kod icrası |
| `apply_patch` | `diff` | unified diff → `agent/fix` budağına commit; testlərə toxunan patch rədd | **yüksək** — insan təsdiqi |
| `git_diff` | — | `main...agent/fix` fərqi | aşağı |

## 4. Prompt engineering (qısa)

System prompt ([v3](../src/repo_agent/prompts/system_v3.md)) rolu, məqsədi, uğur meyarını, mühiti, iş axınını, alət seçimi bələdçisini, təhlükəsizlik qaydalarını, tələbə rejimini, dil qaydasını və **JSON cavab sxemini** təyin edir. Versiyalar və dəyişikliklər: [CHANGELOG.md](../src/repo_agent/prompts/CHANGELOG.md). Hər log faylı prompt versiyasını və SHA-256 hash-ını saxlayır.

## 5. Risklər və tədbirlər

| Risk | Tədbir |
|---|---|
| Kod icrası (ən təhlükəli alət) | network namespace (`unshare -n`), socket guard (ehtiyat), timeout + process group kill, RLIMIT CPU/AS/FSIZE, API açarsız mühit |
| Repozitoriyada prompt injection (README, şərh) | çıxış `<tool_output trust="untrusted">` ilə hasarlanır, skaner xəbərdarlıq əlavə edir, prompt qaydası; zərər isə onsuz da mümkün deyil (testlər read-only, shell/push yoxdur) |
| Agent testi dəyişib "keçirir" | testlər chmod 0444, `apply_patch` testlərə toxunanı rədd edir, hər test icrasından əvvəl/sonra SHA-256 yoxlaması |
| Sonsuz dövr / xərc | addım, alət çağırışı, token və $ limiti; limitdə təhlükəsiz dayanma və istifadəçiyə mesaj |
| Model "düzəldi" deyir, amma düzəlmədi | status kodda yoxlanılır; ziddiyyət `claim_mismatch` (halüsinasiya) kimi qeyd olunur |
| API xətaları / rate limit | eksponensial backoff + jitter, `Retry-After`; təkrarlanmayan xətalarda aydın mesaj |
| Açarların sızması | `.env` (gitignore), loglarda maskalama, sandbox mühitində açar yoxdur |
| Colab-da `unshare` olmaya bilər | avtomatik aşkarlama → socket guard ehtiyatı; rejim hər log/hesabatda göstərilir |
