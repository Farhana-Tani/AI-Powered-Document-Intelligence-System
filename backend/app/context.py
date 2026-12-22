import threading

from .config import Settings
from .db import make_engine, make_session_factory
from .embeddings import make_embedder
from .extraction.llm import AnthropicClient
from .models import Base
from .worker import JobQueue


class Context:
    """Everything the pipeline and API share. Built once per app; injectable for tests."""

    def __init__(self, settings: Settings | None = None, llm=None, embedder=None):
        self.settings = settings or Settings()
        self.settings.upload_dir.mkdir(parents=True, exist_ok=True)
        self.engine = make_engine(self.settings.database_url)
        Base.metadata.create_all(self.engine)
        self.Session = make_session_factory(self.engine)
        self.embedder = embedder or make_embedder(self.settings)
        if llm is None and self.settings.anthropic_api_key and self.settings.extraction_mode != "rules":
            llm = AnthropicClient(self.settings.anthropic_api_key, self.settings.anthropic_model)
        self.llm = llm
        self.settings.effective_mode = self.settings.extraction_mode if llm else "rules"
        self.persist_lock = threading.Lock()  # serialises the short save+validate step so duplicate checks see each other
        self.queue = JobQueue(self)
