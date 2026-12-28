# Jupyter AI Notebook

Phiên bản **Jupyter Notebook 7 thật** (giống **99–100%** giao diện gốc, tương thích tuyệt đối file `.ipynb`, phím tắt, `ipywidgets`, `pandas`, `matplotlib`, `scikit-learn`) được tích hợp sẵn **Trợ lý AI** (hỗ trợ **Google Gemini**, **OpenAI**, **Ollama**, **Groq**, **LM Studio**...).

Được đóng gói sẵn **Docker** để bạn **deploy miễn phí lên Render** lấy 1 đường link HTTPS cố định — lên máy trường chỉ cần mở Chrome vào link là thực hành ngay, **không cần cài gì lên máy trường**.

---

## Cách 1: Deploy miễn phí lên Render (Không cần thẻ tín dụng) *(Khuyên dùng)*

1. Đẩy thư mục dự án này lên một repo **GitHub** (có thể để **Private** — không chứa `node_modules/` hay `lib/`; `jupyter_ai_notebook/labextension/` đã build sẵn!).
2. Đăng nhập [https://dashboard.render.com](https://dashboard.render.com) bằng GitHub.
3. Bấm **New + → Web Service** (hoặc **Blueprint** để tự nhận file `render.yaml`) → chọn repo GitHub vừa tạo.
4. Cấu hình (nếu tạo thủ công):
   - **Language / Runtime:** `Docker`
   - **Instance Type:** `Free` (512 MB RAM, 0.1 vCPU, 750 giờ/tháng)
5. Thêm biến môi trường (**Environment Variables**):
   - `JUPYTER_PASSWORD` = mật khẩu đăng nhập notebook của bạn *(bắt buộc)*
   - `GEMINI_API_KEY` = API key miễn phí từ [Google AI Studio](https://aistudio.google.com/apikey) *(tùy chọn — cũng có thể nhập sau trong nút ⚙ trên web)*
   - `AI_PROVIDER` = `gemini`
   - `AI_MODEL` = `gemini-3.8-flash` *(hoặc `gemini-3.1-pro-preview`)*
6. Bấm **Deploy Web Service**. Chờ ~3–5 phút build xong là bạn có link cố định dạng:
   ```
   https://jupyter-ai-notebook-xxxx.onrender.com
   ```

> **Lưu ý khi dùng Render Free:**
> - Server tự "ngủ" sau 15 phút không dùng (mở lại chờ ~50–60 giây).
> - Ổ cứng tạm sẽ reset khi container khởi động lại → **cuối buổi thực hành nhớ bấm `File → Download` để lưu file `.ipynb` về máy / Google Drive!**
> - Với RAM 512 MB, chạy mượt Python, `numpy`, `pandas`, `matplotlib` cơ bản (không nên train model ML lớn trên server free).

*(Lưu ý: Hugging Face Spaces hiện đã chuyển Docker/Gradio sang gói trả phí PRO — nếu bạn có sẵn PRO thì cùng `Dockerfile` này vẫn deploy thẳng lên Hugging Face Spaces được.)*

---

## Cách 2: Chạy trực tiếp trên máy cá nhân / máy trường (Local)

Không cần Node.js (giao diện đã build sẵn trong `jupyter_ai_notebook/labextension/`).

- **Windows:** Bấm đúp file `start.bat` (hoặc chạy `python start.py`).
- **macOS / Linux:** Chạy `./start.sh` (hoặc `python3 start.py`).

Trình duyệt sẽ tự mở Jupyter Notebook 7 kèm nút `✨ AI`. Nếu bạn dùng **Ollama** local (`http://localhost:11434/v1`), không cần API key!

---

## Phát triển & Kiểm thử

```bash
# Chạy unit tests backend
python -m pytest -v

# Build lại frontend (chỉ cần Node.js khi sửa src/ hoặc style/)
npm install
npm run build:prod
```
