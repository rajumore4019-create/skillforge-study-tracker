# Bug Report Template

Use this standardized template when filing UI, API, database, or mobile responsiveness issues for SkillForge.

---

## Bug Title
`[Area] Short summary of the issue` *(e.g. `[Tasks] Horizontal overflow on 320px mobile screen`)*

## Severity
- [ ] **Critical** (App crash, 500 error, data loss, authentication bypass, blocked core flow)
- [ ] **High** (Major feature broken, incorrect metrics/timestamps, broken form submission)
- [ ] **Medium** (Layout overlap on tablet/mobile, confusing validation message, minor UI glitch)
- [ ] **Low** (Cosmetic alignment tweak, typo)

## Environment (Browser & Device)
- **URL:** `https://skillforge-study-tracker.onrender.com/...`
- **Browser & Version:** *(e.g. Chrome 131 / Microsoft Edge 131 / Safari Mobile 18)*
- **Device & Viewport Width:** *(e.g. Desktop 1920px, Laptop 1366px, Tablet 768px, Mobile 390px, Small Mobile 320px)*
- **Commit / Release SHA:** *(e.g. `fa50869`)*

## Steps to Reproduce
1. Navigate to `...`
2. Click / submit `...`
3. Observe `...`

## Expected Result
Describe clearly what should happen (status code, UI feedback, database state).

## Actual Result
Describe what actually happened (include error message or HTTP status code without exposing secrets).

## Screenshot or Evidence
Attach a screenshot, DevTools console error log, or failing `pytest` / Playwright trace here.
