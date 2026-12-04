# 罐头杀菌釜台 · cc-canretort-lab

罐头装罐至出库合格单合规台（其他垂类 · 罐头杀菌釜）。

- 端口：**13800**
- 栈：aiohttp + SQLite；多 HTML 真翻页 + **右侧蒸汽银灰抽屉**导航
- 主链：装罐批 → 排气封口 → 杀菌釜曲线 → F0累计 → 冷却减压 → 商检抽样 → 保温试验 → 出库合格单
- 登录：`dispatcher` / `canretort`（最高权限，登录页已预填）；`observer` / `canretort`（只读）

```powershell
python scripts/_baseline_thickness.py cc-canretort-lab
python scripts/_smoke_lab_access.py --dir claude-workspace/cc-canretort-lab
```