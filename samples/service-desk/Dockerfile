# The sample service desk app: a test fixture, not part of the pipeline.
# Dependabot keeps the base image's pinned digest, and the pinned packages, up to date.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

LABEL org.opencontainers.image.source=https://github.com/BillMath2/enterprise-application-ci-cd
LABEL org.opencontainers.image.description="Sample service desk app for Entra identity as code"

WORKDIR /app
# MSAL, signxml, and what they need, each checked against its recorded hash, from built
# packages only.
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements.txt
COPY app.py saml_page.py ./

# Not root: the app needs no privileges.
USER 65534
EXPOSE 8000
CMD ["python", "app.py"]
