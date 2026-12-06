# 地瓜号头屏表情

在浏览器中打开 [表情预览](../../app/android/app/src/main/assets/digua_face.html)，可以逐个查看或连续播放 21 种表情。App 的选船卡片和驾驶舱内置同一份 SVG。ESP32-S3 头屏按 LVGL 的刷新周期插值并绘制对应的矢量路径。

`expressions.mjs` 定义双端共用的白底、深色线条和各表情的关键帧。每段动画回到起始姿态以便循环。切换表情时，两端都从正在显示的姿态过渡 320 毫秒。待机扫视和 5.6 秒眨眼周期参考[官方培训第 30 页](https://hackathon.d-robotics.cc/training/1/#/30)。

在本目录中修改关键帧后重新生成 Android 的 `digua_face.html` 和固件的 `digua_face_timelines.h`，并一同提交。Gradle 和 ESP-IDF 直接使用生成物。

```sh
npm ci
npm run build
```
