# The sample service desk app: a test fixture, not part of the pipeline.
# Dependabot keeps the base image's pinned digest, and the pinned packages, up to date.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

LABEL org.opencontainers.image.source=https://github.com/BillMath2/enterprise-application-ci-cd
LABEL org.opencontainers.image.description="Sample service desk app for Entra identity as code"

WORKDIR /app
# MSAL, signxml, PyJWT, and what they need, each checked against its recorded hash, from built
# packages only.
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements.txt
COPY *.py ./

# Not root: the app needs no privileges.
USER 65534
EXPOSE 8000
CMD ["python", "app.py"]
