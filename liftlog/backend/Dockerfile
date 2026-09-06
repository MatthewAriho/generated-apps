FROM python:3.11-slim

WORKDIR /app

# No apt step: openpyxl and the rest ship manylinux wheels, so nothing here
# needs system libraries. Adding apt would also couple the image build to
# deb.debian.org, which has broken a deploy in this repo before.

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Both the API and the frontend it serves. Built from the app root so static/
# is inside the build context — Docker cannot COPY from a parent directory.
COPY backend/ /app/
COPY static/ /static/

ENV STATIC_DIR=/static

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
