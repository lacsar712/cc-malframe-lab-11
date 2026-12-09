# cc-malframe-lab

畸形字节流对抗编解码台（系统与存储垂类）基线脚手架。

- 栈：Flask 3.0.3 + Waitress + 多页 HTML + SQLite
- 登录：admin / admin123
- 端口：15000
- 主链：样本入库 → 魔数帧解析 → 压缩解压 → 归档展开 → 校验核验 → 对抗报告 → 放行签发

## 跨步锁（坏魔数禁跨步开校验）

坏头字节（非 `MF01`）禁止跨过帧解析/压缩解压/归档中游直接开校验写口，入库工作台、
校验附页、报告策略队列（含放行签发）同锁：

- 后端硬闸 `services/chain_guard.py`：写口沿 `展档→解压→帧→样本` / `核验→…→样本`
  回溯，坏魔数、断链、坏态分别以稳定拒因码拒绝：
  `MAG_GUARD_BAD_HEAD` / `MAG_GUARD_BROKEN_CHAIN` / `MAG_GUARD_BAD_STAGE` /
  `MAG_GUARD_DUP_KEY`（同键双开）。
- 同键进程锁 + SQLite 唯一索引双保险，双席并发抢跨步核只许一单落库。
- 半包流式重放 `POST /api/gate/replay`：单字节/半包/整包三切法拒因码必须一致
  （`stable=true`），否则页面“流式复现”指示亮失败。
- `GET /api/gate/guard` 三册账实对账：坏头影子摘要不计正式、假绿报告亮红；
  徽标互斥，坏头徽与可核徽永不并写，同一键现行结局禁止双开。
- 页面均标出跨步锁状态、核验拒因码与流式复现指示。

```powershell
cd claude-workspace/cc-malframe-lab
docker compose up -d --build
```

自检：

```powershell
python ../scripts/_baseline_thickness.py cc-malframe-lab
python ../scripts/_smoke_lab_access.py --dir .
```

