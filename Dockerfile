FROM python:3.11-slim

# Non-root user UID 1000 (required by Hugging Face Spaces)
RUN useradd -m -u 1000 user

ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=7860 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MALLOC_ARENA_MAX=2 \
    PYTHONMALLOC=malloc

WORKDIR /app

# Install Jupyter Notebook 7 + common data-science/ML practice libraries
RUN pip install --upgrade pip setuptools wheel && \
    pip install \
      "notebook>=7.0,<8" \
      "jupyter_server>=2.7,<3" \
      "ipykernel>=6.25" \
      "ipywidgets>=8.0" \
      numpy \
      pandas \
      matplotlib \
      scipy \
      scikit-learn \
      seaborn \
      plotly \
      networkx \
      wordcloud \
      statsmodels \
      openpyxl \
      xlrd \
      pypdf

# Copy Python package + prebuilt labextension (zero Node.js needed in container)
COPY pyproject.toml README.md ./
COPY jupyter-config ./jupyter-config
COPY jupyter_ai_notebook ./jupyter_ai_notebook
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN pip install --no-deps --no-build-isolation . && \
    sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh && \
    chmod +x /usr/local/bin/docker-entrypoint.sh && \
    mkdir -p /home/user/notebooks && \
    chown -R user:user /home/user /app

USER user
WORKDIR /home/user/notebooks

EXPOSE 7860

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
