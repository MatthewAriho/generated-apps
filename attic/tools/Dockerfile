# The programs behind Attic's Tools tab, kept in a box of their own: they open files
# from anywhere, so they get no network and none of your folders (see run.sh).
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg vainfo intel-media-va-driver-non-free \
      ghostscript qpdf poppler-utils ocrmypdf tesseract-ocr-eng \
      libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
      fonts-liberation2 fonts-crosextra-carlito fonts-crosextra-caladea fonts-dejavu-core fonts-noto-color-emoji \
      python3-venv \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tools/
RUN python3 -m venv /tools/venv && /tools/venv/bin/pip install --no-cache-dir -q -r /tools/requirements.txt
COPY worker.py do.py /tools/
# They arrive as private as they are on the NAS, and the box doesn't run as root.
RUN chmod 644 /tools/worker.py /tools/do.py
CMD ["/tools/venv/bin/python", "/tools/worker.py"]
