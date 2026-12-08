# 🤖 HƯỚNG DẪN VẬN HÀNH STUDIO V8 MULTI-CAST DÀNH CHO MUSE AI (8 GIỌNG CẢM XÚC • 11 VIDEO NỀN • 14 NHẠC NỀN)

Tài liệu này giúp **Muse AI** điều khiển **Brainrot Studio V8 Multi-Cast** tại `D:\Download\Tool\Tool Brainrot Video` để tạo video TikTok 9:16 sống động như một cuộc trò chuyện thật trên Threads: **mỗi bình luận là một nhân vật giọng đọc & sắc thái cảm xúc riêng biệt**, không còn bị đều đều một giọng.

---

## 1. Kho Tài Nguyên Mở Rộng Trong Bản V8

* **8 Nhân Vật Lồng Tiếng Việt Bản Xứ (`VOICE_PERSONAS`)**:
  1. `hoaimy` — **👧 Hoài My** (Nữ trẻ tự nhiên — dẫn bài gốc mượt mà)
  2. `namminh` — **👦 Nam Minh** (Nam điềm đạm — kể chuyện mặn)
  3. `linh_genz` — **💃 Thảo Linh GenZ** (Nữ cao nhí nhảnh — hóng biến / flex)
  4. `hoang_savage` — **😎 Minh Hoàng** (Nam trẻ lanh lẹ — cà khịa cực bén)
  5. `chu_tu_tram` — **🧔 Chú Tư Trầm Đời** (Nam trầm ấm — phán câu chí mạng / tỉnh bơ)
  6. `chi_tu_drama` — **👩‍💼 Chị Tư Xéo Xắt** (Nữ alto đanh đá — bóc phốt căng)
  7. `be_bong` — **🐣 Bé Bông Vô Tri** (Giọng cute ngơ ngác — hợp câu hỏi *"ủa gì vậy?"*)
  8. `gtts` — **🤖 Chị Google** (Giọng meme kinh điển)
* **7 Sắc Thái Ngữ Điệu Cảm Xúc (`voice_emotion`)**:
  `narrator` (dẫn chuyện), `shock` (sốc/chấn động), `savage` (cà khịa), `hype` (hào hứng/flex), `confused` (ngơ ngác/lên giọng câu hỏi `?`), `sad` (tâm sự/chậm trầm), `deadpan` (tỉnh bơ vô tri).
* **14 Bản Nhạc Nền BGM (`assets/bgm/`)**:
  `bgm-monkeys-spinning.mp3`, `bgm-sneaky-snitch.mp3`, `bgm-fluffing-a-duck.mp3`, `bgm-sneaky-adventure.mp3`, `bgm-investigations.mp3`, `bgm-tuba-hiphop-funny.mp3`, `bgm-quirky-clarinet-meme.mp3`, `bgm-pixel-peeker-polka.mp3`, `bgm-carefree-ukulele.mp3`, `bgm-local-forecast-elevator.mp3` + 4 bài synth dự phòng.
* **11 Video Nền 9:16 (`assets/bg/`)**:
  `satisfying_balls_neon.mp4` (Bóng nảy vòng Neon ASMR), `satisfying_pendulum.mp4` (Sóng con lắc), `cyberpunk_highway.mp4`, `neon_tunnel_loop.mp4`, `chill_night_bokeh.mp4` (Mưa đêm Bokeh hợp tâm sự), `clouds_sunset_sky.mp4`, `ocean_waves_aerial.mp4`, `sufway.mp4`, `minecraft_bg.mp4`, `minecraft_bg2.mp4`, `minecraft_bg3.mp4`.

---

## 2. Cơ Chế Lồng Tiếng Đa Nhân Vật (`multi_cast`)

* Chọn `#select-tts` = `"multi_cast"` (**Mặc định khuyên dùng**):
  * Hệ thống tự động nhận diện giới tính tên tài khoản (`author`) và sắc thái nội dung bình luận để phân vai từ **8 nhân vật** trên, cam kết **không bao giờ trùng giọng giữa 2 cảnh liên tiếp**.
  * Trên từng thẻ cảnh, Muse AI hoặc người dùng có thể đổi riêng giọng cảnh `i` qua `#scene-voice-{i}` và cảm xúc qua `#scene-emotion-{i}`, rồi bấm `[data-tts="{i}"]` để nghe thử ngay giọng nhân vật đó.
  * Bấm `#btn-remix-sfx` (`🎲 Phối Lại Giọng, Meme & SFX`) để đạo diễn lại toàn bộ dàn diễn viên lồng tiếng + Hình Meme + SFX chỉ với 1 cú nhấp.

---

## 3. Cấu Trúc JSON Toàn Năng `#ai-json-editor` (V8)

```json
{
  "tts_provider": "multi_cast",
  "gtts_tempo": 1.32,
  "tiktok_safe": true,
  "bgm_choice": "bgm-sneaky-snitch.mp3",
  "bgm_volume": 0.16,
  "bg_choice": "auto_mood_bg",
  "subtitle_style": "off",
  "scenes": [
    {
      "text_to_read": "Tên này đủ píc chưa ạ? Đặng Tiểu Thư!",
      "voice_id": "linh_genz",
      "voice_emotion": "hype",
      "image_to_show": "preview_cache/sess_xxx/main.png",
      "meme_sfx": "anime-wow.mp3",
      "meme_image": "none",
      "transition_sfx": "trans-swoosh-deep.wav"
    },
    {
      "text_to_read": "Cụ về rồi đây... Nguyễn Bỉnh Khiêm.",
      "voice_id": "chu_tu_tram",
      "voice_emotion": "deadpan",
      "image_to_show": "preview_cache/sess_xxx/comment_01.png",
      "meme_sfx": "what-da-hell.mp3",
      "meme_image": "meme-shocked-guy.jpg",
      "meme_image_duration_sec": 1.5,
      "transition_sfx": "trans-whip-snap.wav"
    }
  ],
  "tiktok_caption": "Mỗi người một nết bình luận luôn á trời 😭💀 #threads #tramhongchuyen #xuhuong"
}
```
