# 融合评分版部署

先按[原生版](../README.md)准备工具、板端库、录像及上板前检查。在根目录运行 `native/score/build.sh` 和 `native/score/package.sh`。在板端独立目录解包并核验 SHA256SUMS，执行 `sudo ./board.sh score`，确认逐项对照通过并恢复 base。保留本机对应的 bundle 目录。不要与普通张量包混用。

## 实车启动

通过 score 独立验证后，运行 `native/score/floor.sh target/score/bundle.XXXXXXXX`，参数为已解包并通过验证的评分包目录。生成的新包内含启用 fused-score 的 floor 和 motor。按原生版上板前检查，在新的独立目录校验包，转发本机回环 8765 后执行 `sudo ./board.sh floor-score`。启动会重新对拍并核验相机首帧，默认待命。用户按住 H 或执行按钮才授权运动。松手停车，无自动避障。普通 floor 仍使用原张量包。
