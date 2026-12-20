FROM python:3.12-slim
WORKDIR /collector
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
ENV TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY collector.py foodmate.py foodmate_standards.py foodmate_laws.py foodmate_literature.py test_collector.py test_foodmate.py test_foodmate_standards.py test_foodmate_literature.py ./
ENTRYPOINT ["python", "foodmate.py"]
