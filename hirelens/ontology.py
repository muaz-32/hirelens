"""A small, hand-curated skill and domain catalogue.

The catalogue does three jobs:
  1. canonicalises names ("k8s" -> "Kubernetes") so exact matches are cheap and deterministic,
  2. gives each skill a short category ("deep learning framework") that is appended to the
     text we embed. bge-small embeds bare product names poorly; "PyTorch (deep learning
     framework)" lands next to "deep learning frameworks", while bare "PyTorch" does not,
  3. powers the deterministic extractor used by the offline mock provider.

Skills that are not in the catalogue still work: the LLM extractor returns a name and a
category for anything it finds, and matching falls back to embeddings.

Aliases prefixed with "=" are matched case-sensitively (e.g. "Go", "R").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Concept:
    name: str
    category: str
    aliases: tuple[str, ...]
    is_group: bool = False  # True for "class of skills" requirements such as "cloud platforms"


_SKILLS: list[tuple[str, str, tuple[str, ...]]] = [
    # Languages
    ("Python", "programming language", ("python", "python3")),
    ("Java", "programming language", ("java",)),
    ("JavaScript", "programming language for the web", ("javascript", "es6")),
    ("TypeScript", "typed programming language for the web", ("typescript",)),
    ("Go", "programming language", ("golang", "=Go")),
    ("Rust", "systems programming language", ("rust",)),
    ("C++", "systems programming language", ("c++", "cpp")),
    ("C#", "programming language for .NET", ("c#", ".net")),
    ("Swift", "programming language for Apple platforms", ("swift",)),
    ("Kotlin", "programming language for Android and JVM", ("kotlin",)),
    ("SQL", "database query language", ("sql", "t-sql")),
    ("R", "statistical programming language", ("=R",)),
    ("Bash", "shell scripting", ("bash", "shell scripting", "shell scripts")),
    # ML / AI
    ("PyTorch", "deep learning framework", ("pytorch",)),
    ("TensorFlow", "deep learning framework", ("tensorflow",)),
    ("Keras", "deep learning library", ("keras",)),
    ("scikit-learn", "machine learning library", ("scikit-learn", "sklearn", "scikit learn")),
    ("pandas", "Python data analysis library", ("pandas",)),
    ("NumPy", "numerical computing library", ("numpy",)),
    ("Hugging Face Transformers", "NLP model library", ("hugging face", "huggingface")),
    ("MLflow", "ML experiment tracking and MLOps", ("mlflow",)),
    ("LLM fine-tuning", "large language model training", ("fine-tuning", "fine-tuned", "fine tuning", "lora", "qlora")),
    ("prompt engineering", "LLM application design", ("prompt engineering", "prompt design")),
    ("RAG", "retrieval-augmented generation for LLMs", ("=RAG", "retrieval-augmented generation", "retrieval augmented generation")),
    ("FAISS", "vector similarity search library", ("faiss",)),
    ("pgvector", "vector database extension for PostgreSQL", ("pgvector",)),
    ("Pinecone", "managed vector database", ("pinecone",)),
    ("NLP", "natural language processing", ("=NLP", "natural language processing")),
    ("computer vision", "image understanding with machine learning", ("computer vision", "object detection", "image classification")),
    ("deep learning", "neural network modelling", ("deep learning", "neural networks", "neural network")),
    ("machine learning", "predictive modelling", ("machine learning", "ml models")),
    ("A/B testing", "online experimentation", ("a/b testing", "a/b tests", "a/b test", "ab testing", "experimentation")),
    ("statistics", "statistical analysis", ("statistics", "statistical", "regression analysis", "hypothesis testing")),
    # Data engineering & analytics
    ("Apache Spark", "distributed data processing", ("spark", "pyspark")),
    ("Apache Airflow", "workflow orchestration for data pipelines", ("airflow",)),
    ("dbt", "data transformation tool", ("dbt",)),
    ("Apache Kafka", "event streaming platform", ("kafka",)),
    ("Snowflake", "cloud data warehouse", ("snowflake",)),
    ("BigQuery", "cloud data warehouse", ("bigquery",)),
    ("Redshift", "cloud data warehouse", ("redshift",)),
    ("ETL", "data pipeline development", ("=ETL", "=ELT", "etl pipelines", "data pipelines", "data pipeline")),
    ("Tableau", "BI and data visualisation tool", ("tableau",)),
    ("Power BI", "BI and data visualisation tool", ("power bi", "powerbi")),
    ("Looker", "BI and data visualisation tool", ("looker",)),
    ("Excel", "spreadsheet analysis", ("excel", "spreadsheets", "vlookup", "pivot tables")),
    # Databases
    ("PostgreSQL", "relational SQL database", ("postgresql", "postgres")),
    ("MySQL", "relational SQL database", ("mysql",)),
    ("MongoDB", "NoSQL document database", ("mongodb",)),
    ("Redis", "in-memory key-value store and cache", ("redis",)),
    ("Elasticsearch", "search engine", ("elasticsearch",)),
    ("DynamoDB", "NoSQL key-value database", ("dynamodb",)),
    # Cloud & DevOps
    ("AWS", "cloud platform", ("aws", "amazon web services")),
    ("GCP", "cloud platform", ("gcp", "google cloud")),
    ("Azure", "cloud platform", ("azure",)),
    ("Docker", "containerisation", ("docker", "dockerfile", "dockerfiles", "containerized", "containerised")),
    ("Kubernetes", "container orchestration", ("kubernetes", "k8s", "=EKS", "=GKE")),
    ("Helm", "Kubernetes package manager", ("helm",)),
    ("Terraform", "infrastructure as code", ("terraform",)),
    ("Ansible", "configuration management", ("ansible",)),
    ("CI/CD", "continuous integration and delivery pipelines", ("ci/cd", "continuous integration", "continuous delivery", "continuous deployment")),
    ("GitHub Actions", "CI/CD service", ("github actions",)),
    ("Jenkins", "CI/CD server", ("jenkins",)),
    ("GitLab CI", "CI/CD service", ("gitlab ci",)),
    ("Linux", "operating system administration", ("linux", "unix")),
    ("Prometheus", "monitoring and metrics", ("prometheus",)),
    ("Grafana", "monitoring dashboards", ("grafana",)),
    ("Git", "version control", ("git",)),
    ("microservices", "distributed service architecture", ("microservices", "microservice")),
    ("distributed systems", "scalable systems design", ("distributed systems", "distributed system")),
    ("REST APIs", "web API design", ("rest api", "rest apis", "restful", "rest endpoints")),
    ("GraphQL", "API query language", ("graphql",)),
    ("gRPC", "RPC framework", ("grpc",)),
    # Backend frameworks
    ("FastAPI", "Python web framework", ("fastapi",)),
    ("Django", "Python web framework", ("django",)),
    ("Flask", "Python web framework", ("flask",)),
    ("Spring Boot", "Java web framework", ("spring boot",)),
    ("Node.js", "JavaScript backend runtime", ("node.js", "nodejs")),
    # Frontend
    ("React", "frontend UI framework", ("react", "react.js", "reactjs")),
    ("Next.js", "React web framework", ("next.js", "nextjs")),
    ("Vue.js", "frontend UI framework", ("vue", "vue.js")),
    ("Angular", "frontend UI framework", ("angular",)),
    ("HTML", "web markup", ("html", "html5")),
    ("CSS", "web styling", ("css", "css3", "sass", "tailwind")),
    ("Jest", "JavaScript testing framework", ("jest",)),
    ("Cypress", "end-to-end web testing framework", ("cypress",)),
    ("Redux", "frontend state management", ("redux",)),
    ("accessibility", "web accessibility (a11y)", ("accessibility", "wcag", "a11y")),
    # Mobile
    ("iOS development", "Apple mobile platform development", ("=iOS",)),
    ("SwiftUI", "Apple UI framework", ("swiftui",)),
    ("UIKit", "Apple UI framework", ("uikit",)),
    ("Android development", "Android mobile platform development", ("android",)),
    ("React Native", "cross-platform mobile framework", ("react native",)),
    ("Xcode", "Apple development environment", ("xcode",)),
    # Testing & practice
    ("pytest", "Python testing framework", ("pytest",)),
    ("unit testing", "software testing", ("unit tests", "unit testing", "test-driven", "=TDD")),
    ("Agile", "software delivery methodology", ("agile", "scrum")),
    # Marketing
    ("SEO", "search engine optimisation", ("=SEO", "search engine optimization", "search engine optimisation")),
    ("Google Analytics", "web analytics", ("google analytics", "=GA4")),
    ("content strategy", "marketing content planning", ("content strategy", "content marketing", "editorial calendar")),
    ("paid social", "social media advertising", ("paid social", "facebook ads", "meta ads", "linkedin ads")),
    ("Google Ads", "search advertising", ("google ads", "adwords", "=SEM")),
    ("HubSpot", "marketing automation CRM", ("hubspot",)),
    ("email marketing", "email campaign marketing", ("email marketing", "email campaigns", "newsletter campaigns")),
    ("copywriting", "marketing writing", ("copywriting",)),
    ("Salesforce", "CRM platform", ("salesforce",)),
    # Business / soft
    ("stakeholder management", "communication and collaboration", ("stakeholder management", "stakeholders")),
    ("project management", "delivery planning", ("project management",)),
    ("mentoring", "team leadership", ("mentored", "mentoring", "mentorship")),
    ("technical writing", "documentation", ("technical writing", "technical documentation")),
    ("financial modelling", "financial analysis", ("financial modeling", "financial modelling", "financial models")),
    ("accounting", "finance and bookkeeping", ("accounting", "bookkeeping", "=GAAP")),
]

# Phrases JDs use for a *class* of skills. A resume never needs the literal phrase; a member of
# the class (PyTorch for "deep learning frameworks") satisfies it via embedding similarity.
_GROUPS: list[tuple[str, str, tuple[str, ...]]] = [
    ("deep learning frameworks", "deep learning framework", ("deep learning frameworks", "deep learning framework", "dl frameworks")),
    ("cloud platforms", "cloud platform", ("cloud platforms", "cloud platform", "public cloud", "major cloud provider", "cloud provider")),
    ("relational databases", "relational SQL database", ("relational databases", "relational database", "rdbms", "sql databases")),
    ("NoSQL databases", "NoSQL database", ("nosql databases", "nosql")),
    ("container orchestration", "container orchestration", ("container orchestration",)),
    ("infrastructure as code", "infrastructure as code", ("infrastructure as code", "=IaC")),
    ("BI tools", "BI and data visualisation tool", ("bi tools", "bi tool", "business intelligence tools", "data visualization tools", "data visualisation tools")),
    ("data warehouses", "cloud data warehouse", ("data warehouses", "data warehouse", "data warehousing")),
    ("vector databases", "vector database and similarity search", ("vector databases", "vector database", "vector stores", "vector search")),
    ("frontend frameworks", "frontend UI framework", ("frontend frameworks", "frontend framework", "modern javascript frameworks", "modern javascript framework")),
    ("Python web frameworks", "Python web framework", ("python web frameworks", "python web framework")),
    ("monitoring tools", "monitoring and metrics", ("monitoring tools", "observability tooling", "observability")),
    ("workflow orchestration", "workflow orchestration for data pipelines", ("workflow orchestration", "orchestration tools")),
    ("version control", "version control", ("version control",)),
    ("marketing automation", "marketing automation CRM", ("marketing automation",)),
]

DOMAINS: dict[str, tuple[str, ...]] = {
    "fintech": ("fintech", "payments", "banking", "financial services", "trading platform", "lending"),
    "healthcare": ("healthcare", "clinical", "patient", "hospital", "health records", "medical"),
    "e-commerce": ("e-commerce", "ecommerce", "online retail", "marketplace", "online store", "checkout"),
    "retail": ("retail", "store operations", "merchandising"),
    "SaaS": ("saas", "b2b software", "subscription software"),
    "legal tech": ("legal tech", "legaltech", "law firm", "contract review", "legal documents"),
    "consumer apps": ("consumer app", "consumer apps", "consumer mobile", "app store"),
    "logistics": ("logistics", "supply chain", "fleet", "last-mile delivery"),
    "education": ("edtech", "education", "learning platform", "students"),
    "media": ("media", "publishing", "newsroom", "streaming"),
    "gaming": ("gaming", "game studio", "video game"),
}

SENIORITY_WORDS: dict[str, tuple[str, ...]] = {
    "intern": ("intern", "internship"),
    "junior": ("junior", "entry-level", "entry level", "graduate"),
    "senior": ("senior", "sr."),
    "lead": ("lead", "staff", "principal", "head of"),
}


def _alias_pattern(alias: str) -> re.Pattern[str]:
    case_sensitive = alias.startswith("=")
    text = alias[1:] if case_sensitive else alias
    body = re.escape(text)
    # Word-ish boundaries that also respect symbols such as "C++", "C#", ".NET", "Node.js".
    pattern = rf"(?<![\w+#/.-]){body}(?![\w+#]|-\w|&)"
    return re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)


@lru_cache(maxsize=1)
def concepts() -> tuple[Concept, ...]:
    out = [Concept(n, c, a) for n, c, a in _SKILLS]
    out += [Concept(n, c, a, is_group=True) for n, c, a in _GROUPS]
    return tuple(out)


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[Concept, re.Pattern[str]]]:
    pats: list[tuple[Concept, re.Pattern[str]]] = []
    for concept in concepts():
        for alias in (concept.name, *concept.aliases):
            if concept.name in ("Go", "R", "RAG", "NLP", "ETL", "SEO") and alias == concept.name:
                alias = "=" + alias  # short names are only safe case-sensitively
            pats.append((concept, _alias_pattern(alias)))
    # Longer aliases first so "React Native" wins over "React", "GitHub Actions" over "Git".
    pats.sort(key=lambda cp: -len(cp[1].pattern))
    return pats


@lru_cache(maxsize=1)
def _by_lower_name() -> dict[str, Concept]:
    index: dict[str, Concept] = {}
    for concept in concepts():
        for alias in (concept.name, *concept.aliases):
            index.setdefault(alias.lstrip("=").lower(), concept)
    return index


def lookup(name: str) -> Concept | None:
    """Map a free-text skill name to a catalogue concept, if we know it."""
    key = re.sub(r"\s+", " ", name.strip().lower())
    if key in _by_lower_name():
        return _by_lower_name()[key]
    key = key.rstrip("s")  # crude plural folding: "REST API" / "neural networks"
    return _by_lower_name().get(key)


def canonical(name: str) -> str:
    concept = lookup(name)
    return concept.name if concept else name.strip()


def find_mentions(text: str) -> list[tuple[Concept, int, int]]:
    """All non-overlapping catalogue mentions in text, as (concept, start, end)."""
    taken: list[tuple[int, int]] = []
    found: list[tuple[Concept, int, int]] = []
    for concept, pat in _patterns():
        for m in pat.finditer(text):
            s, e = m.span()
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            found.append((concept, s, e))
    found.sort(key=lambda t: t[1])
    return found


def find_domains(text: str) -> list[str]:
    low = text.lower()
    hits = []
    for domain, keys in DOMAINS.items():
        if any(re.search(rf"(?<!\w){re.escape(k)}(?!\w)", low) for k in keys):
            hits.append(domain)
    return hits


def canonical_domain(name: str) -> str:
    low = name.strip().lower()
    for domain, keys in DOMAINS.items():
        if low == domain.lower() or low in keys:
            return domain
    return name.strip()
