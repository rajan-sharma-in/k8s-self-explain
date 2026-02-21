from fastapi import FastAPI
from pydantic import BaseModel
from sentence_transformers import SentenceTransformer

app = FastAPI()
model = SentenceTransformer("intfloat/e5-small-v2")

class EmbRequest(BaseModel):
    model: str | None = None
    input: str

@app.post("/v1/embeddings")
async def embeddings(req: EmbRequest):
    text = req.input
    if isinstance(text, list):
        texts = text
    else:
        texts = [text]
    vecs = model.encode(texts).tolist()
    data = []
    for i, v in enumerate(vecs):
        data.append({"index": i, "embedding": v})
    return {"data": data}

@app.get("/healthz")
async def health():
    return {"status": "ok"}
