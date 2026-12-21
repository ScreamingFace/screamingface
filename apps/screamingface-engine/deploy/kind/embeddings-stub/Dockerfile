# embeddings-stub — a stand-in for an OpenAI-compatible embedding server inside a kind cluster
# (OME-2183, the similarity vote). Build context is THIS directory, as for aigw-stub: the stub has
# no path dependency on the rest of the monorepo.
#
#   docker build -t embeddings-stub:kind apps/screamingface-engine/deploy/kind/embeddings-stub
FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn
COPY main.py ./main.py
EXPOSE 8080
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
