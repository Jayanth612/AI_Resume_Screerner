"""Canonical skill taxonomy, synonym/alias normalization, and token-safe matching."""

from __future__ import annotations

import re
from typing import Dict, List, Set, Tuple

# Canonical skill -> list of aliases/synonyms (all matched case-insensitively with boundaries)
SKILL_SYNONYMS: Dict[str, List[str]] = {
    "Python": ["python", "py", "python3", "python 3"],
    "JavaScript": ["javascript", "js", "ecmascript", "es6", "es2015"],
    "TypeScript": ["typescript", "ts"],
    "Java": ["java", "java 8", "java 11", "java 17", "core java"],
    "C++": ["c++", "cpp"],
    "C#": ["c#", "csharp", "c-sharp"],
    "C": ["c language", "ansi c"],
    "Go": ["golang", "go lang"],
    "Rust": ["rust", "rust-lang"],
    "R": ["r language", "r programming", "rstudio"],
    "SQL": ["sql", "t-sql", "pl/sql", "plsql"],
    "PostgreSQL": ["postgresql", "postgres", "psql"],
    "MySQL": ["mysql"],
    "SQLite": ["sqlite", "sqlite3"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "elastic search", "elk"],
    "DynamoDB": ["dynamodb"],
    "React": ["react", "reactjs", "react.js"],
    "Next.js": ["next.js", "nextjs"],
    "Vue.js": ["vue", "vuejs", "vue.js"],
    "Angular": ["angular", "angularjs"],
    "Node.js": ["node.js", "nodejs", "node js"],
    "Express.js": ["express", "expressjs", "express.js"],
    "FastAPI": ["fastapi", "fast api"],
    "Django": ["django"],
    "Flask": ["flask"],
    "Spring Boot": ["spring boot", "springboot", "spring framework", "spring"],
    "HTML/CSS": ["html", "html5", "css", "css3", "tailwind", "tailwindcss"],
    "Machine Learning": ["machine learning", "ml"],
    "Deep Learning": ["deep learning", "dl", "neural networks", "neural network"],
    "Natural Language Processing": ["natural language processing", "nlp", "text mining"],
    "Computer Vision": ["computer vision", "cv", "image processing"],
    "Large Language Models": ["llm", "llms", "large language models", "generative ai", "genai", "rag"],
    "Scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
    "PyTorch": ["pytorch", "torch"],
    "TensorFlow": ["tensorflow", "tf"],
    "Keras": ["keras"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "SciPy": ["scipy"],
    "OpenCV": ["opencv", "cv2"],
    "spaCy": ["spacy"],
    "Hugging Face": ["huggingface", "hugging face", "transformers"],
    "LangChain": ["langchain"],
    "Apache Spark": ["spark", "pyspark", "apache spark"],
    "Apache Kafka": ["kafka", "apache kafka"],
    "Airflow": ["airflow", "apache airflow"],
    "Docker": ["docker", "containers", "containerization"],
    "Kubernetes": ["kubernetes", "k8s"],
    "AWS": ["aws", "amazon web services", "ec2", "s3", "lambda", "sagemaker"],
    "Azure": ["azure", "microsoft azure"],
    "GCP": ["gcp", "google cloud", "google cloud platform", "bigquery"],
    "Terraform": ["terraform", "iac"],
    "CI/CD": ["ci/cd", "cicd", "github actions", "gitlab ci", "jenkins"],
    "Git": ["git", "github", "gitlab", "bitbucket"],
    "Linux": ["linux", "ubuntu", "bash", "shell scripting"],
    "REST API": ["rest", "restful", "rest api", "restful api", "rest apis"],
    "GraphQL": ["graphql"],
    "Microservices": ["microservices", "microservice architecture"],
    "System Design": ["system design", "distributed systems"],
    "Pytest": ["pytest", "unit testing", "unittest"],
    "Tableau": ["tableau"],
    "Power BI": ["power bi", "powerbi"],
    "Excel": ["excel", "microsoft excel", "ms excel"],
    "Agile/Scrum": ["agile", "scrum", "kanban", "jira"],
    "OCR": ["ocr", "tesseract", "pytesseract"],
    "Data Structures & Algorithms": ["data structures", "algorithms", "dsa"],
}

# Build reverse lookup alias -> canonical
ALIAS_TO_CANONICAL: Dict[str, str] = {}
for canonical, aliases in SKILL_SYNONYMS.items():
    ALIAS_TO_CANONICAL[canonical.lower()] = canonical
    for alias in aliases:
        ALIAS_TO_CANONICAL[alias.lower()] = canonical

# Precompile safe regexes for each alias (handles C++, C#, .js, slashes cleanly)
_COMPILED_PATTERNS: List[Tuple[re.Pattern[str], str, str]] = []
for alias, canonical in sorted(ALIAS_TO_CANONICAL.items(), key=lambda x: -len(x[0])):
    escaped = re.escape(alias)
    pattern = re.compile(rf"(?<![a-zA-Z0-9_+#.]){escaped}(?![a-zA-Z0-9_+#])", re.IGNORECASE)
    _COMPILED_PATTERNS.append((pattern, alias, canonical))


def normalize_skill_name(raw_skill: str) -> str:
    """Normalize a skill string through the alias taxonomy, preserving title if unknown."""
    key = raw_skill.strip().lower()
    if not key:
        return ""
    if key in ALIAS_TO_CANONICAL:
        return ALIAS_TO_CANONICAL[key]
    # Strip trailing dots or common qualifiers
    stripped = key.rstrip(".")
    if stripped in ALIAS_TO_CANONICAL:
        return ALIAS_TO_CANONICAL[stripped]
    return raw_skill.strip()


def find_skills_in_text(
    text: str,
    extra_target_skills: List[str] | None = None,
) -> List[Tuple[str, str]]:
    """
    Find canonical skills in text using boundary-safe regex matching.

    Returns list of (canonical_name, matched_alias) deduplicated per canonical skill.
    """
    if not text:
        return []

    found: Dict[str, str] = {}
    for pattern, alias, canonical in _COMPILED_PATTERNS:
        if canonical in found:
            continue
        if pattern.search(text):
            found[canonical] = alias

    if extra_target_skills:
        for raw in extra_target_skills:
            canon = normalize_skill_name(raw)
            if not canon or canon in found:
                continue
            escaped = re.escape(raw.strip())
            if not escaped:
                continue
            pat = re.compile(rf"(?<![a-zA-Z0-9_+#.]){escaped}(?![a-zA-Z0-9_+#])", re.IGNORECASE)
            if pat.search(text):
                found[canon] = raw.strip()

    return list(found.items())


def infer_skill_cooccurrence_profiles(skills: Set[str]) -> List[str]:
    """Identify higher-level capability profiles implied by skill co-occurrence."""
    lower_skills = {s.lower() for s in skills}
    profiles: List[str] = []

    if {"python", "pandas", "sql"} & lower_skills == {"python", "pandas", "sql"} or (
        "python" in lower_skills and "scikit-learn" in lower_skills
    ):
        profiles.append("Data Science / Analytics Stack")
    if ("pytorch" in lower_skills or "tensorflow" in lower_skills) and (
        "deep learning" in lower_skills or "large language models" in lower_skills or "computer vision" in lower_skills
    ):
        profiles.append("Applied ML / AI Engineering Stack")
    if ("python" in lower_skills or "node.js" in lower_skills or "java" in lower_skills) and (
        "fastapi" in lower_skills or "django" in lower_skills or "spring boot" in lower_skills or "rest api" in lower_skills
    ):
        profiles.append("Backend API Engineering Stack")
    if "react" in lower_skills and ("typescript" in lower_skills or "javascript" in lower_skills):
        profiles.append("Modern Frontend Stack")
    if ("docker" in lower_skills and "kubernetes" in lower_skills) or (
        ("aws" in lower_skills or "azure" in lower_skills or "gcp" in lower_skills) and "ci/cd" in lower_skills
    ):
        profiles.append("Cloud / DevOps Infrastructure Stack")

    return profiles
