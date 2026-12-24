"""单机答辩模式。独立 SQLite 数据库，哈希向量与原文摘录，全程不请求外部模型。"""

import os
import sys
from pathlib import Path

import uvicorn
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import ModelOption, Settings, override_settings
from app.db.models import Chunk, Document, User
from app.db.session import init_db, session_scope
from app.services.auth_service import AuthService
from app.services.kb_service import KnowledgeBaseService

# 仅限本地教学的虚构资料。
SAMPLES = {
    "人事与行政": {
        "新员工入职指南.md": "入职当天请携带身份证、学历证明和银行卡到人力资源部办理入职手续。\n入职培训安排在每周一上午九点，地点为三楼培训室。",
        "请假与考勤管理办法.md": "请假须至少提前一个工作日在办公系统提交请假申请，由直属主管审批。\n紧急请假可先电话告知主管，返岗后一个工作日内补交申请。",
    },
    "财务制度": {
        "差旅报销流程.md": "差旅报销需在出差结束后十个工作日内提交报销单，附出差审批单、行程单及发票。\n财务审核通过后五个工作日内打款。",
        "办公用品采购规范.md": "办公用品采购由部门助理汇总需求，每月二十日前将采购申请提交行政部。单笔采购超过五千元需附三家供应商报价。",
    },
    "信息技术支持": {
        "远程办公接入指南.md": "远程办公需通过服务台申请 VPN 权限，经部门主管审批后使用企业账号和动态验证码登录。\nVPN 连接失败时请提交服务工单，附错误截图和设备编号。",
        "设备领用与归还.md": "设备领用请携带工牌前往二楼信息中心签署领用单。\n设备归还前请先备份工作资料，再由信息中心核验资产编号并办理归还。",
    },
}


def prepare(cfg):
    with session_scope() as db:
        auth = AuthService(db, cfg)
        if db.scalar(select(User.id).limit(1)) is None:
            admin = auth.create_account("admin", "Admin_demo26", admin=True)
            auth.create_account("member", "Member_demo26")
            service = KnowledgeBaseService(db, cfg, current_user=admin)
            for name, files in SAMPLES.items():
                kb = service.create_knowledge_base(name, "内部培训示例资料", visibility="all")
                for filename, content in files.items():
                    service.create_document(kb.id, filename, content.encode(), 500, 50, "hybrid")

        # 从已编辑的分块恢复内存索引，保留启停状态，不覆盖用户修改。
        service = KnowledgeBaseService(db, cfg)
        for chunk in db.scalars(select(Chunk)):
            service._sync_chunk_vector(chunk)
        pending = db.scalars(select(Document.id).where(Document.status.in_(["pending", "parsing"]))).all()
    for doc_id in pending:
        service.ingest_document_sync(doc_id)


def main():
    default = Path("D:/ai_demo/缓存/codex/rag-graduation") if os.name == "nt" else ROOT / "data" / "graduation"
    directory = Path(os.getenv("RAG_DEMO_DIR", default)).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    cfg = Settings()
    cfg.app.debug = False
    cfg.app.host = "127.0.0.1"
    cfg.app.port = int(os.getenv("RAG_DEMO_PORT", "8000"))
    cfg.app.log_dir = str(directory / "logs")
    cfg.app.upload_dir = str(directory / "uploads")
    cfg.app.allowed_extensions = [".pdf", ".md", ".markdown", ".txt", ".docx", ".pptx"]
    cfg.mysql.url_override = f"sqlite:///{(directory / 'demo.db').as_posix()}"
    cfg.milvus.provider = "memory"
    cfg.embedding.provider = "hash"
    cfg.embedding.model = "hash-1024"
    cfg.rerank.enabled = False
    cfg.llm.provider = "extractive"
    cfg.llm.default_model = "extractive"
    cfg.llm.models = [ModelOption(value="extractive", label="本地原文摘录")]
    cfg.captcha.debug_expose = os.getenv("RAG_DEMO_EXPOSE_CAPTCHA") == "1"
    override_settings(cfg)
    from app.main import app
    init_db(cfg)
    prepare(cfg)
    uvicorn.run(app, host=cfg.app.host, port=cfg.app.port)


if __name__ == "__main__":
    main()
