---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 8ec96934281b1de136731ccf94968b6e_4957c482ddc911f1bc42525400638852
    ReservedCode1: 2MAGWP3KTMUAj302O/G4nF7oyhTlBwU3VNuzb2PalhyKrftZgSVvOOY6NbCVbE3c7dYpl4Dg4o4oogfJ2+5NRRcRgVvAOB+DDhWxhfOblpWaxIpBrQyaBaKWBdzMZ4nJi55gTG92p0ocZTAGPEJ7Eov9ilXC0HsH2ant8NA6f3izIoHJBF0tzcPyT1g=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 8ec96934281b1de136731ccf94968b6e_4957c482ddc911f1bc42525400638852
    ReservedCode2: 2MAGWP3KTMUAj302O/G4nF7oyhTlBwU3VNuzb2PalhyKrftZgSVvOOY6NbCVbE3c7dYpl4Dg4o4oogfJ2+5NRRcRgVvAOB+DDhWxhfOblpWaxIpBrQyaBaKWBdzMZ4nJi55gTG92p0ocZTAGPEJ7Eov9ilXC0HsH2ant8NA6f3izIoHJBF0tzcPyT1g=
---

# agent-skills — المستخرجة من addyosmani/agent-skills

المصدر: https://github.com/addyosmani/agent-skills (رخصة MIT، النص الأصلي في `LICENSE` و `UPSTREAM-README.md`)

تم تحميل المستودع كاملاً وتنظيم مخرجات قابلة للاستخدام مباشرة: **25 مهارة** + مجلد `references` المشترك + 9 أوامر جاهزة (`commands/*.toml`).

## البنية

```
agent-skills/
├── skills/<name>/SKILL.md     ← 25 مهارة (المجموع ~7.3 ألف سطر)
├── references/*.md            ← مراجع مشتركة (security / performance / testing / DoD ...)
├── commands/*.toml            ← أوامر جاهزة: spec, planning, test, review, ship, simplify...
├── LICENSE / UPSTREAM-README.md
└── README-ar.md               ← هذا الملف
```

المسارات النسبية `../../references/...` داخل كل SKILL.md تعمل كما هي لأن البنية محفوظة (skills/<name>/ + references/ على نفس المستوى).

## المهارات الموصى بها لمشاريعك (10)

| الأولوية | المهارة | لماذا تناسبك |
|---|---|---|
| 1 | `constraint-driven-development` | الأقوى في الحزمة (26K): تثبيت القيود كآليات قابلة للتحقق بدل النصائح، فيها `references/floor-guard.md` + `scripts/` جاهزة |
| 2 | `spec-driven-development` | كتابة spec قبل الكود — يتوافق مع عادتك في كتابة specs بالإنجليزية |
| 3 | `planning-and-task-breakdown` | تفكيك المهام لمشاريع Gradle متعددة الوحدات |
| 4 | `incremental-implementation` | تسليم على دفعات صغيرة مع بوابة Definition of Done |
| 5 | `test-driven-development` | حاسم لـ Kotlin/Compose و FastAPI |
| 6 | `code-review-and-quality` | مراجعة 5 محاور قبل الدمج |
| 7 | `security-and-hardening` | مباشر على شغل LLM Red-Team + Logging للأسرار |
| 8 | `debugging-and-error-recovery` | يكمل حلقة تشخيص الانهيار التي بنيتها (CrashActivity) |
| 9 | `ci-cd-and-automation` | GitHub Actions — البناء السحابي الذي تعتمد عليه |
| 10 | `doubt-driven-development` | مراجعة الافتراضات قبل التسليم (مفيد في أبحاث الأمان) |

باقي المهارات موجودة أيضاً: `using-agent-skills` (راوتر يوجّه لأي مهارة)، `context-engineering`, `frontend-ui-engineering`, `api-design`, `data-modeling`, `documentation-and-adr`, `refactoring-and-tech-debt`, `observability`, `performance`, `release-and-versioning`, `migration-and-upgrade`, `onboarding-and-knowledge-transfer`, `product-thinking`, `prompt-and-eval-design`, `research-and-spike`.

## طريقة الاستخدام (بدون كمبيوتر)

1. فك الضغط على الهاتف أو استخدم الملفات كما هي.
2. ضع المجلد داخل مستودع المشروع:
   - Claude Code: `.claude/skills/<name>/SKILL.md`
   - Cursor / Codex / أي agent يقرأ AGENTS.md: `.agent/skills/` أو `.cursor/rules` (انسخ محتوى SKILL.md كقاعدة)
   - أو اربطه بـ `AGENTS.md` بسطر: `Skills live in .agent/skills/ — read the relevant SKILL.md before starting a task.`
3. في Marvis (هذه البيئة) لا تُحمّل تلقائياً: أرفق الملف المطلوب أو انسخ مقتطف منه في الطلب، وسأطبّقه كقواعد عمل.

## ملاحظة توافق

`constraint-driven-development` يحتوي `scripts/` — قد تحتاج Node/Shell لتشغيلها في CI، وليست مطلوبة للقراءة فقط.
*（内容由AI生成，仅供参考）*
