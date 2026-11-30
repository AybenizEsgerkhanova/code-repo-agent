# eval_results/

Qiymətləndirmə nəticələri buraya yazılır (`repo-agent-eval --out eval_results/<ad>`):

| Fayl | Məzmun |
|---|---|
| `results.jsonl` | hər icra üçün bir sətir: yoxlamalar, alətlər, addımlar, token, xərc, latency |
| `summary.md` | dillərə görə ayrıca cədvəllər, kateqoriyalar, qrafiklər, model seçimi, uğursuz icralar |
| `summary.json` | eyni aqreqatlar maşın üçün |
| `success_by_language.png`, `cost_vs_success.png` | qrafiklər |
| `logs/*.jsonl` | hər tapşırığın addım-addım logu (tələb 9) |

Qovluğun məzmunu `.gitignore`-dadır. Təhvil üçün final nəticələri commit etmək istəsəniz: `git add -f eval_results/main`.
