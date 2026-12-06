# A1–A5 车顶定位码

普通打印机先用 [A4 打印稿](2d/A1-A5-A4.pdf)。选 **实际大小 100%**，黑色码框为 **20 × 20 mm**。保留白边，箭头朝车头。

| 车号 | ArUco ID | 2D 图 | 3D 模型 |
| --- | --- | --- | --- |
| A1 | 1 | [PNG](2d/marker_01_A1.png) | [STL 组件](3d/A1/) |
| A2 | 2 | [PNG](2d/marker_02_A2.png) | [STL 组件](3d/A2/) |
| A3 | 3 | [PNG](2d/marker_03_A3.png) | [STL 组件](3d/A3/) |
| A4 | 4 | [PNG](2d/marker_04_A4.png) | [STL 组件](3d/A4/) |
| A5 | 5 | [PNG](2d/marker_05_A5.png) | [STL 组件](3d/A5/) |

五套都使用 `DICT_4X4_50`。3D 多色打印时，同车号的 `white_base` 和 `black_bits` 作为同一对象的两个部件导入，分别设为哑光白和黑。单喷嘴可用 `combined`，在 1.0 mm 换料。3D 码片的前向凸耳朝车头。比赛配置使用 A1–A4，A5 为备用车。

[场地标定图](calibration/) 单独存放。当前主控按 ID 10–13 的中心和比赛区域的四角标定全场坐标。测试单张车码是否能读出时，可以只用 A1。[四角位置](../../docs/protocols/markers.md)
