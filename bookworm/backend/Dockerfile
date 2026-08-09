FROM python:3.11-slim

WORKDIR /app

# NOTE: no apt-get step. PyMuPDF and Pillow ship self-contained manylinux
# wheels, so no system libs (libgl1/libglib2.0-0 were vestigial OpenCV deps and
# nothing imports cv2). Dropping apt also removes the build's dependency on
# reaching deb.debian.org — which was failing with "Temporary failure resolving
# 'deb.debian.org'" and breaking the whole deploy.

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
