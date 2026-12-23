---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 8ec96934281b1de136731ccf94968b6e_d38d04dadddd11f1bc42525400638852
    ReservedCode1: ddGhFqiIeh05IHsmvSFEbHJiRIjUOEKS36yi9lCRivPaWO13skZeODngf2KmN6IziSJ9PBFzujlSrc7zIGhTpjUu4tLlyMmLDCkVNW5pz4cvd84Bs9yoPTzHcfgyHP2m7xjwNuUnwymHXPnekqEkmjdH00dbXcEwvv4UUPWCO8y7b0XqwG2xXwxxfrY=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 8ec96934281b1de136731ccf94968b6e_d38d04dadddd11f1bc42525400638852
    ReservedCode2: ddGhFqiIeh05IHsmvSFEbHJiRIjUOEKS36yi9lCRivPaWO13skZeODngf2KmN6IziSJ9PBFzujlSrc7zIGhTpjUu4tLlyMmLDCkVNW5pz4cvd84Bs9yoPTzHcfgyHP2m7xjwNuUnwymHXPnekqEkmjdH00dbXcEwvv4UUPWCO8y7b0XqwG2xXwxxfrY=
---

# Graphify Skill — دليل عربي مختصر

مهارة (Skill) لمشروع **Graphify-Labs/graphify**، مأخوذة من الفرع `v8`
(التاريخ: 2026-11-11). تحوّل أي مجلد (كود + وثائق + PDF + سكيما SQL + إعدادات)
إلى **knowledge graph** قابل للاستعلام، بمخرجات: `graph.html` + `graph.json` + `GRAPH_REPORT.md`.

الترخيص: Apache-2.0 (ملف LICENSE مرفق). المصدر: https://github.com/Graphify-Labs/graphify

---

## 1. محتوى الحزمة

| المسار | الوصف |
|---|---|
| `SKILL.md` | المهارة الأم (50KB): كل الأوامر، خطوات التنفيذ، وقواعد الاستعلام |
| `variants/SKILL-*.md` | نسخ مخصّصة لكل منصة (codex, claude-بديل, cursor عبر agents, copilot, opencode, kilo, kiro, trae, vscode, windows, devin, aider, amp, claw, droid, pi) |
| `references/query.md` | مرجع الاستعلام (BFS/DFS، صياغة الأسئلة، حدود السياق) |
| `references/extraction-spec.md` | مواصفة الاستخراج: أنواع العقد والحواف ووسوم الثقة |
| `references/update.md` | التحديث التزايدي (`--update`) |
| `references/exports.md` | التصدير: HTML/SVG/GraphML/Neo4j/FalkorDB/Wiki |
| `references/hooks.md` | خطافات git والمساعدين |
| `references/add-watch.md` | إضافة روابط وفيديو + وضع المراقبة |
| `references/transcribe.md` | تفريغ الصوت/الفيديو |
| `references/github-and-merge.md` | دمج خرائط متعددة + تكامل GitHub |
| `always-on/*.md` | ملفات تعليمات جاهزة تُلصق في `AGENTS.md` / `.cursor/rules/` / `CLAUDE.md` … لجعل المساعد يستخدم الخريطة دائمًا |

> ملاحظة: `variants/` تحتوي نصوص المهارة كما تُولَّد لكل منصة؛ الفروق بينها صغيرة
> (أسماء الملفات التي تُكتب، وآلية الخطافات). استخدم `SKILL.md` كمرجع أساسي.

---

## 2. الاستخدام

### أ) مع حزمة Python (الطريقة الرسمية)
```bash
uv tool install graphifyy      # انتبه: اسم الحزمة بحرفين y، والأمر graphify
graphify install               # يسجّل المهارة عند المساعد المكتشَف تلقائيًا
```
ثم داخل المساعد:
```
/graphify .
```

### ب) بدون تثبيت (يدويًا)
انسخ محتوى الحزمة إلى مسار المهارات عند مساعدك:
- Claude Code: `.claude/skills/graphify/SKILL.md` + مجلد `references/`
- Codex / OpenCode: أضف إلى `AGENTS.md` محتوى `variants/SKILL-codex.md`
- Cursor: `.cursor/rules/graphify.mdc` بمحتوى `variants/SKILL-agents.md`
- VS Code Copilot: `.github/instructions/` بمحتوى `variants/SKILL-vscode.md`

### ج) الأوامر الأكثر فائدة
```bash
/graphify .                                  # بناء الخريطة للمجلد الحالي
/graphify . --update                         # تحديث تزايدي للملفات المتغيّرة فقط
/graphify . --no-viz                         # بدون HTML (أسرع، مناسب للهاتف/المعالج الضعيف)
graphify query "ما يربط auth بقاعدة البيانات؟"
graphify path "UserService" "DatabasePool"   # أقصر مسار + ثقة الحافة الأضعف
graphify explain "RateLimiter"
graphify export callflow-html                # مخطط تدفق معماري Mermaid
/graphify . --mcp                            # تشغيل سيرفر MCP للوصول من Agent
```

---

## 3. حدود يجب معرفتها

- تحليل الكود بـtree-sitter **محلي وبدون LLM** (صفر توكنز). أما تمريرة الوثائق/الصور/الصوت
  فتحتاج backend تحدّده أنت.
- التسميات العنقودية تحتاج سياقًا: `--batch-size 40` لنافذة 8k.
- `export html` افتراضيًا 5000 عقدة؛ فوقها عرض مجمّع (`--node-limit N`).
- بدون حزمة `leiden` يستخدم Louvain بصمت، وتغييرها يعيد تسمية كل المجتمعات.
- يحتاج Python 3.10+، وللتفريغ الصوتي ffmpeg.
- المشروع كبير وسريع الحركة (1635 issue مفتوحة) — لا تفترض ثبات الواجهة بين الإصدارات.
*（内容由AI生成，仅供参考）*
