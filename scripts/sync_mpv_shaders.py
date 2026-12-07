#!/usr/bin/env python3
"""Cross-platform mpv GLSL shader sync engine matching Sync-MpvShaders.ps1."""

from __future__ import annotations

import argparse
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

USER_AGENT = "Sync-MpvShaders-Py/1.0"

OFFICIAL_MANIFEST: list[dict[str, str]] = [
    {
        "Id": "CfL_Prediction",
        "Category": "Chroma 色度升採樣",
        "TargetRel": "CfL/CfL_Prediction.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "Artoriuz",
        "Repo": "glsl-chroma-from-luma-prediction",
        "Branch": "main",
        "RepoPath": "CfL_Prediction.glsl",
        "RawUrl": "https://raw.githubusercontent.com/Artoriuz/glsl-chroma-from-luma-prediction/main/CfL_Prediction.glsl",
        "License": "MIT",
        "GpuTier": "強內顯 / 中階獨顯",
        "Deps": "需要 vo=gpu-next 支援內建 //!PARAM；4:2:0 色度升採樣自動觸發",
        "Desc": "AV1 CfL 靈感閉式線性迴歸色度重建（官方最新版已含防過度外推保護）",
    },
    {
        "Id": "CfL_Prediction_Lite",
        "Category": "Chroma 色度升採樣",
        "TargetRel": "CfL/CfL_Prediction_Lite.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "Artoriuz",
        "Repo": "glsl-chroma-from-luma-prediction",
        "Branch": "main",
        "RepoPath": "CfL_Prediction_Lite.glsl",
        "RawUrl": "https://raw.githubusercontent.com/Artoriuz/glsl-chroma-from-luma-prediction/main/CfL_Prediction_Lite.glsl",
        "License": "MIT",
        "GpuTier": "內顯 iGPU（極輕量）",
        "Deps": "無額外依賴；4:2:0 片源自動啟用",
        "Desc": "CfL_Prediction 輕量化極速版，適合內顯 / 4K 影片高幀率播放",
    },
    {
        "Id": "JointBilateral",
        "Category": "Chroma 色度升採樣",
        "TargetRel": "CfL/JointBilateral.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "Artoriuz",
        "Repo": "glsl-joint-bilateral",
        "Branch": "main",
        "RepoPath": "JointBilateral.glsl",
        "RawUrl": "https://raw.githubusercontent.com/Artoriuz/glsl-joint-bilateral/main/JointBilateral.glsl",
        "License": "MIT",
        "GpuTier": "內顯 iGPU",
        "Deps": "內建 //!PARAM (chroma_offset_x/y, distance_coeff, intensity_coeff)",
        "Desc": "以亮度引導色度的聯合雙邊濾波色度升採樣，減少彩邊溢色",
    },
    {
        "Id": "KrigBilateral",
        "Category": "Chroma 色度升採樣",
        "TargetRel": "CfL/KrigBilateral.glsl",
        "SourceKind": "Gist",
        "GistOwner": "igv",
        "GistId": "a015fc885d5c22e6891820ad89555637",
        "GistFile": "KrigBilateral.glsl",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "中階獨顯",
        "Deps": "計算量高於 CfL_Lite；4:2:0 片源自動啟用",
        "Desc": "經典 Kriging + 雙邊權重色度升採樣（igv 原版）",
    },
    {
        "Id": "FSRCNNX_x2_8-0-4-1",
        "Category": "超解析（寫實/通用 2x）",
        "TargetRel": "FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl",
        "SourceKind": "ReleaseAsset",
        "Owner": "igv",
        "Repo": "FSRCNN-TensorFlow",
        "AssetName": "FSRCNNX_x2_8-0-4-1.glsl",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "內顯 iGPU / 入門獨顯",
        "Deps": "LUMA 2x 放大（建議放縮倍率 > 1.2x 時使用）",
        "Desc": "經典寫實/通用 2x CNN 亮度超解析（畫質自然、效能親民）",
    },
    {
        "Id": "FSRCNNX_x2_16-0-4-1",
        "Category": "超解析（寫實/通用 2x）",
        "TargetRel": "FSRCNNX/FSRCNNX_x2_16-0-4-1.glsl",
        "SourceKind": "ReleaseAsset",
        "Owner": "igv",
        "Repo": "FSRCNN-TensorFlow",
        "AssetName": "FSRCNNX_x2_16-0-4-1.glsl",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "中高階獨顯",
        "Deps": "LUMA 2x 放大（建議放縮倍率 > 1.2x 時使用）",
        "Desc": "16 特徵通道進階版 FSRCNNX 2x（細節比 8-0-4-1 更銳利豐富）",
    },
    {
        "Id": "FSR",
        "Category": "放大＋銳化（AMD/NV 通用）",
        "TargetRel": "AMD/FSR.glsl",
        "SourceKind": "Gist",
        "GistOwner": "agyild",
        "GistId": "82219c545228d70c5604f865ce0b0ce5",
        "GistFile": "FSR.glsl",
        "License": "MIT",
        "GpuTier": "內顯 iGPU",
        "Deps": "原生內建 11 個 //!PARAM（Sharpness, UpscaleMode 等），需 vo=gpu-next",
        "Desc": "AMD FidelityFX Super Resolution 1.0 (EASU 放大 + RCAS 銳化完整即時調參版)",
    },
    {
        "Id": "CAS-scaled",
        "Category": "銳化",
        "TargetRel": "AMD/CAS-scaled.glsl",
        "SourceKind": "Gist",
        "GistOwner": "agyild",
        "GistId": "bbb4e58298b2f86aa24da3032a0d2ee6",
        "GistFile": "CAS-scaled.glsl",
        "License": "MIT",
        "GpuTier": "內顯 iGPU（極輕量）",
        "Deps": "原生內建 //!PARAM Sharpness (0.0~1.0)，需 vo=gpu-next",
        "Desc": "AMD Contrast Adaptive Sharpening 對比自適應銳化（幾乎不增加噪點）",
    },
    {
        "Id": "NVScaler",
        "Category": "放大＋銳化（AMD/NV 通用）",
        "TargetRel": "NV/NVScaler.glsl",
        "SourceKind": "Gist",
        "GistOwner": "agyild",
        "GistId": "7e8951915b2bf24526a9343d951db214",
        "GistFile": "NVScaler.glsl",
        "License": "MIT",
        "GpuTier": "內顯 iGPU",
        "Deps": "原生內建 //!PARAM Sharpness；跨廠牌 GPU 皆可跑",
        "Desc": "NVIDIA Image Scaling (NIS) 邊緣自適應放大＋銳化單 Pass 版",
    },
    {
        "Id": "SSimSuperRes_RT",
        "Category": "原版 Scale 畫質強化",
        "TargetRel": "SSim/SSimSuperRes_RT.glsl",
        "SourceKind": "Gist",
        "GistOwner": "igv",
        "GistId": "2364ffa6e81540f29cb7ab4c9bc05b6b",
        "GistFile": "SSimSuperRes.glsl",
        "LocalRtPatch": "ssim-thr-0.5",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "內顯 iGPU",
        "Deps": "專為補強 mpv 內建 --scale 設計；本地自動注入 //!PARAM THR (0.0~1.0)",
        "Desc": "SSIM 結構相似感知反振鈴超分後處理（放大時自動修正邊緣銳利度）",
    },
    {
        "Id": "SSimDownscaler_RT",
        "Category": "降採樣（4K 播於 1080p）",
        "TargetRel": "SSim/SSimDownscaler_RT.glsl",
        "SourceKind": "Gist",
        "GistOwner": "igv",
        "GistId": "36508af3ffc84410fe39761d6969be10",
        "GistFile": "SSimDownscaler.glsl",
        "LocalRtPatch": "ssim-thr-0.0",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "內顯 iGPU",
        "Deps": "★ 強烈建議於 mpv.conf 設 linear-downscaling=no；本地注入 //!PARAM THR",
        "Desc": "4K 影片縮小播放必備的高保真降採樣（減少摩爾紋與細節糊化）",
    },
    {
        "Id": "adaptive-sharpen_RT",
        "Category": "銳化",
        "TargetRel": "Adaptive_sharpen/adaptive-sharpen_RT.glsl",
        "SourceKind": "Gist",
        "GistOwner": "igv",
        "GistId": "8a77e4eb8276753b54bb94c1c50c317e",
        "GistFile": "adaptive-sharpen.glsl",
        "LocalRtPatch": "adaptive-sharpen-str",
        "License": "BSD-2-Clause",
        "GpuTier": "內顯 iGPU / 入門獨顯",
        "Deps": "本地自動注入 //!PARAM STR (0.0~2.0, 預設 1.0)，需 vo=gpu-next",
        "Desc": "依畫面局部對比動態決定銳化強度的經典自適應銳化",
    },
    {
        "Id": "PixelClipper",
        "Category": "抗振鈴",
        "TargetRel": "ETC/PixelClipper.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "Artoriuz",
        "Repo": "glsl-pixel-clipper",
        "Branch": "main",
        "RepoPath": "PixelClipper.glsl",
        "RawUrl": "https://raw.githubusercontent.com/Artoriuz/glsl-pixel-clipper/main/PixelClipper.glsl",
        "License": "MIT",
        "GpuTier": "內顯 iGPU",
        "Deps": "搭配銳利型縮放器 (如 Lanczos / EWA Lanczos Sharp) 抑制過沖振鈴",
        "Desc": "輕量化邊緣過沖與色度振鈴裁切修正",
    },
    {
        "Id": "ArtCNN_C4F16",
        "Category": "現代神經網路（推薦主力）",
        "TargetRel": "ArtCNN/ArtCNN_C4F16.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "Artoriuz",
        "Repo": "ArtCNN",
        "Branch": "main",
        "RepoPath": "GLSL/ArtCNN_C4F16.glsl",
        "RawUrl": "https://raw.githubusercontent.com/Artoriuz/ArtCNN/main/GLSL/ArtCNN_C4F16.glsl",
        "License": "MIT",
        "GpuTier": "強內顯 / 中階獨顯",
        "Deps": "需 vo=gpu-next；Compute Shader 架構 (2x LUMA)",
        "Desc": "ArtCNN 輕量即時版（動畫優先，亦支援實景；畫質與效能平衡極佳）",
    },
    {
        "Id": "ArtCNN_C4F32",
        "Category": "現代神經網路（高階）",
        "TargetRel": "ArtCNN/ArtCNN_C4F32.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "Artoriuz",
        "Repo": "ArtCNN",
        "Branch": "main",
        "RepoPath": "GLSL/ArtCNN_C4F32.glsl",
        "RawUrl": "https://raw.githubusercontent.com/Artoriuz/ArtCNN/main/GLSL/ArtCNN_C4F32.glsl",
        "License": "MIT",
        "GpuTier": "中高階獨顯（如 RTX / RX）",
        "Deps": "需 vo=gpu-next；Compute Shader 架構 (2x LUMA)",
        "Desc": "ArtCNN 32 通道高畫質版（線條與紋理極為乾淨，極低偽影）",
    },
    {
        "Id": "CuNNy-4x16-DS",
        "Category": "現代神經網路（2D 動畫）",
        "TargetRel": "CuNNy/CuNNy-4x16-DS.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "funnyplanter",
        "Repo": "CuNNy",
        "Branch": "master",
        "RepoPath": "mpv/ds/CuNNy-4x16-DS.glsl",
        "RawUrl": "https://raw.githubusercontent.com/funnyplanter/CuNNy/master/mpv/ds/CuNNy-4x16-DS.glsl",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "中階獨顯",
        "Deps": "需 vo=gpu-next；2x LUMA 帶降噪與銳化傾向",
        "Desc": "CuNNy 4層16通道去噪銳化動畫超分（D3D11 與 Vulkan 皆可用）",
    },
    {
        "Id": "CuNNy-4x16-DS-Q",
        "Category": "現代神經網路（2D 動畫 DP4A）",
        "TargetRel": "CuNNy/CuNNy-4x16-DS-Q.glsl",
        "SourceKind": "GitHubFile",
        "Owner": "funnyplanter",
        "Repo": "CuNNy",
        "Branch": "master",
        "RepoPath": "mpv/ds/dp4a/CuNNy-4x16-DS-Q.glsl",
        "RawUrl": "https://raw.githubusercontent.com/funnyplanter/CuNNy/master/mpv/ds/dp4a/CuNNy-4x16-DS-Q.glsl",
        "License": "LGPL-3.0-or-later",
        "GpuTier": "中階獨顯（需 DP4A 硬體）",
        "Deps": "★ 必須搭配 vo=gpu-next 與 gpu-api=vulkan",
        "Desc": "CuNNy INT8 DP4A 加速版（支援 Vulkan DP4A 的顯卡速度大幅更快）",
    },
]

ANIME4K_FILES: list[str] = [
    "Anime4K_Clamp_Highlights.glsl",
    "Anime4K_Restore_CNN_M.glsl",
    "Anime4K_Restore_CNN_L.glsl",
    "Anime4K_Upscale_CNN_x2_S.glsl",
    "Anime4K_Upscale_CNN_x2_M.glsl",
    "Anime4K_Upscale_CNN_x2_L.glsl",
    "Anime4K_AutoDownscalePre_x2.glsl",
    "Anime4K_AutoDownscalePre_x4.glsl",
]

SPECS_596: list[dict[str, str]] = [
    {
        "Name": "Alt-scale (garamond13/alt-scale)",
        "Owner": "garamond13",
        "Repo": "alt-scale",
        "Branch": "main",
        "SubDir": "596_alt-scale",
        "Deps": "純 .glsl，無額外 Lua 腳本依賴",
        "Desc": "mpv 內建縮放演算法的 GLSL 重新實作",
    },
    {
        "Name": "HDR Toys (natural-harmonia-gropius/hdr-toys)",
        "Owner": "natural-harmonia-gropius",
        "Repo": "hdr-toys",
        "Branch": "master",
        "SubDir": "596_hdr-toys",
        "Deps": "★ 需要第三方 Lua 腳本（已附於倉庫內），且會接管 HDR->SDR 色調映射",
        "Desc": "特化型進階 HDR 轉 SDR 色調映射與視覺調優管線",
    },
    {
        "Name": "mpv360 (kasper93/mpv360)",
        "Owner": "kasper93",
        "Repo": "mpv360",
        "Branch": "master",
        "SubDir": "596_mpv360",
        "Deps": "★ 需要專屬 Lua 腳本（mpv360.lua）連動滑鼠/鍵盤轉向",
        "Desc": "互動式 360 度全景影片觀看專項著色器與腳本",
    },
    {
        "Name": "Retro (hhirtz/mpv-retro-shaders)",
        "Owner": "hhirtz",
        "Repo": "mpv-retro-shaders",
        "Branch": "master",
        "SubDir": "596_retro",
        "Deps": "純 .glsl（由 libretro/glsl-shaders 移植，低解析復古遊戲特化）",
        "Desc": "CRT 掃描線 / 掌機像素點陣風格復古著色器集合",
    },
]

UPSTREAM_RADAR: list[dict[str, str]] = [
    {"Id": "alt-scale", "Group": "#596 特化", "Url": "https://github.com/garamond13/alt-scale", "GitUrl": "https://github.com/garamond13/alt-scale.git", "Families": "#596: Alt scale", "Gpu": "內顯 iGPU", "Notes": "純 .glsl，mpv 內建縮放重寫（可 -Include596 下載）"},
    {"Id": "hdr-toys", "Group": "#596 特化", "Url": "https://github.com/natural-harmonia-gropius/hdr-toys", "GitUrl": "https://github.com/natural-harmonia-gropius/hdr-toys.git", "Families": "#596: HDR Toys", "Gpu": "中階獨顯", "Notes": "進階 HDR→SDR（★ 需搭配倉庫內 Lua 腳本；可 -Include596 下載）"},
    {"Id": "mpv360", "Group": "#596 特化", "Url": "https://github.com/kasper93/mpv360", "GitUrl": "https://github.com/kasper93/mpv360.git", "Families": "#596: mpv360", "Gpu": "內顯 iGPU", "Notes": "360° 全景互動觀看（★ 需搭配 mpv360.lua；可 -Include596 下載）"},
    {"Id": "mpv-retro-shaders", "Group": "#596 特化", "Url": "https://github.com/hhirtz/mpv-retro-shaders", "GitUrl": "https://github.com/hhirtz/mpv-retro-shaders.git", "Families": "#596: Retro", "Gpu": "內顯~中階 GPU", "Notes": "Libretro CRT/掌機復古濾鏡移植（純 .glsl；可 -Include596 下載）"},
    {"Id": "ACNetGLSL", "Group": "PlayKit 原作者", "Url": "https://github.com/TianZerL/ACNetGLSL", "GitUrl": "https://github.com/TianZerL/ACNetGLSL.git", "Families": "ACNet (CNN/ARNet)", "Gpu": "強內顯~高階獨顯", "Notes": "2D 動畫超分降噪（B4~B64 多檔位）"},
    {"Id": "mpv-prescalers", "Group": "PlayKit 原作者", "Url": "https://github.com/bjin/mpv-prescalers", "GitUrl": "https://github.com/bjin/mpv-prescalers.git", "Families": "RAISR/RAVU, EDI (nnedi3), Pixel-art (superxbr)", "Gpu": "中階~高階獨顯", "Notes": "經典 RAVU / nnedi3 / superxbr 官方倉庫"},
    {"Id": "AN3223-dotfiles", "Group": "PlayKit 原作者", "Url": "https://github.com/AN3223/dotfiles", "GitUrl": "https://github.com/AN3223/dotfiles.git", "Families": "nlmeans, guided (Fast_Guided), Deband", "Gpu": "中階~高階獨顯", "Notes": "AN3223 高品質 NLM 降噪與導向濾波原版"},
    {"Id": "Tsubajashi-mpv", "Group": "PlayKit 原作者", "Url": "https://github.com/Tsubajashi/mpv-settings", "GitUrl": "https://github.com/Tsubajashi/mpv-settings.git", "Families": "ETC (TsubaUP / FineSharp)", "Gpu": "強內顯 / 中階獨顯", "Notes": "TsubaUP 與 FineSharp 等著色器原版"},
    {"Id": "deus0ww-mpv-conf", "Group": "PlayKit 原作者", "Url": "https://github.com/deus0ww/mpv-conf", "GitUrl": "https://github.com/deus0ww/mpv-conf.git", "Families": "CfL (bilateral), AMD (CAS 變體)", "Gpu": "內顯 iGPU", "Notes": "deus0ww 雙邊/對比銳化上游倉庫"},
    {"Id": "AviSynthAiUpscale", "Group": "PlayKit 原作者", "Url": "https://github.com/Alexkral/AviSynthAiUpscale", "GitUrl": "https://github.com/Alexkral/AviSynthAiUpscale.git", "Families": "AiUpscale (2x/3x/4x LineArt & Photo)", "Gpu": "中階~高階獨顯", "Notes": "基於 FSRCNNX 的多倍率 2x/3x/4x 超分權重來源"},
    {"Id": "Unsharp-Gaussian", "Group": "PlayKit 原作者", "Url": "https://github.com/garamond13/Unsharp-mask-and-Gaussian-blur", "GitUrl": "https://github.com/garamond13/Unsharp-mask-and-Gaussian-blur.git", "Families": "USM, ETC (gaussian blur)", "Gpu": "內顯 iGPU", "Notes": "GEGL Unsharp Mask / 高斯模糊 GLSL 原版"},
    {"Id": "HelpSeeker-FSRCNN", "Group": "PlayKit 原作者", "Url": "https://github.com/HelpSeeker/FSRCNN-TensorFlow", "GitUrl": "https://github.com/HelpSeeker/FSRCNN-TensorFlow.git", "Families": "FSRCNNX (LineArt / distort 變體)", "Gpu": "強內顯~高階獨顯", "Notes": "2D 動畫線條強化版 FSRCNNX 上游"},
    {"Id": "bacondither-AdaptiveSharpen", "Group": "PlayKit 原作者", "Url": "https://github.com/bacondither/Adaptive-sharpen", "GitUrl": "https://github.com/bacondither/Adaptive-sharpen.git", "Families": "Adaptive_sharpen", "Gpu": "內顯 iGPU", "Notes": "Adaptive-sharpen 演算法原作者倉庫"},
    {"Id": "mpv-AnimeJaNai", "Group": "PlayKit 原作者", "Url": "https://github.com/the-database/mpv-AnimeJaNai", "GitUrl": "https://github.com/the-database/mpv-AnimeJaNai.git", "Families": "SPAN, ESRGAN (AnimeJaNai)", "Gpu": "中高階~旗艦獨顯", "Notes": "重型 AI 超分著色器（Compute/Pixel 混合，初回預編譯較久）"},
    {"Id": "jersobh-edge", "Group": "PlayKit 原作者", "Url": "https://github.com/jersobh/edge", "GitUrl": "https://github.com/jersobh/edge.git", "Families": "Edge (Edge_RT / Edge_NC_RT)", "Gpu": "內顯 iGPU", "Notes": "EdgeScale 邊緣銳化與放大演算法上游"},
    {"Id": "moonlight-web-MWSR", "Group": "PlayKit 原作者", "Url": "https://github.com/linckosz/moonlight-web", "GitUrl": "https://github.com/linckosz/moonlight-web.git", "Families": "MWSR (up/down)", "Gpu": "內顯 iGPU", "Notes": "MoonlightWeb 超高速縮放演算法上游"},
    {"Id": "snapdragon-gsr", "Group": "PlayKit 原作者", "Url": "https://github.com/SnapdragonStudios/snapdragon-gsr", "GitUrl": "https://github.com/SnapdragonStudios/snapdragon-gsr.git", "Families": "QCOM (SGSR)", "Gpu": "內顯 iGPU", "Notes": "高通 Snapdragon Game Super Resolution 官方算法源"},
    {"Id": "arm-sesr", "Group": "PlayKit 原作者", "Url": "https://github.com/ARM-software/sesr", "GitUrl": "https://github.com/ARM-software/sesr.git", "Families": "SESR (ARM_SESR_M5)", "Gpu": "中高階獨顯", "Notes": "ARM Super-Efficient Super Resolution 官方算法源"},
    {"Id": "gist-agyild-SGSR", "Group": "PlayKit 原作者 Gist", "Url": "https://gist.github.com/agyild/7715b6b1f38427839d58f80884902cab", "GitUrl": "https://gist.github.com/7715b6b1f38427839d58f80884902cab.git", "Families": "QCOM (SGSR.glsl)", "Gpu": "內顯 iGPU", "Notes": "agyild 移植的高通 SGSR mpv 原生參數版"},
    {"Id": "gist-kevinlekiller", "Group": "PlayKit 原作者 Gist", "Url": "https://gist.github.com/kevinlekiller/2ff6d0222fe6dcd81d63fd11e73ff9d1", "GitUrl": "https://gist.github.com/2ff6d0222fe6dcd81d63fd11e73ff9d1.git", "Families": "ETC / 社群濾鏡", "Gpu": "內顯 iGPU", "Notes": "kevinlekiller mpv shader 實作 Gist"},
    {"Id": "gist-voltmtr-lumasharpen", "Group": "PlayKit 原作者 Gist", "Url": "https://gist.github.com/voltmtr/8b4404b4e23129b226b9e64863d3e28b", "GitUrl": "https://gist.github.com/8b4404b4e23129b226b9e64863d3e28b.git", "Families": "USM (LumaSharpen)", "Gpu": "內顯 iGPU", "Notes": "SweetFX LumaSharpen 的 mpv GLSL 移植版 Gist"},
    {"Id": "hooke007-mpv_PlayKit", "Group": "PlayKit 整合主倉庫", "Url": "https://github.com/hooke007/mpv_PlayKit", "GitUrl": "https://github.com/hooke007/mpv_PlayKit.git", "Families": "Canvas, color, eq, mirror, plane, dehaasn, deint, LUT, AA, Deband, WarpSharp + input_plus.lua", "Gpu": "內顯~獨顯", "Notes": "hooke007 自製/整合轉換的 39 家族大倉與 RT 腳本上游"},
]

PRESETS_CONF = """# ========================================================================
# mpv GLSL 著色器參考預設檔（預設不會被 mpv 自動讀取）
# 使用方式（任選一種）：
#   1) 臨時測試：mpv --include="~~/mpv-shaders-presets.conf" --profile=shader-liveaction "影片.mkv"
#   2) 長期引入：在 portable_config\\mpv.conf 最底部加上一行：
#        include="~~/mpv-shaders-presets.conf"
#      需要搭配 SSimDownscaler_RT 時，建議同時於 mpv.conf 加上：
#        linear-downscaling=no
# ========================================================================

[shader-igpu]
profile-desc=內顯輕量組合（CfL 色度精簡版 + AMD CAS 對比銳化）
glsl-shaders="~~/shaders/CfL/CfL_Prediction_Lite.glsl;~~/shaders/AMD/CAS-scaled.glsl"

[shader-liveaction]
profile-desc=寫實影片超分＋銳化（FSRCNNX 8-0-4-1 + CfL + SSimDownscaler_RT + adaptive-sharpen_RT）
linear-downscaling=no
glsl-shaders="~~/shaders/FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl;~~/shaders/Adaptive_sharpen/adaptive-sharpen_RT.glsl"

[shader-anime]
profile-desc=2D 動畫超分（Anime4K Mode A 成套鏈 + CfL_Prediction_Lite）
glsl-shaders="~~/shaders/Anime4K/Anime4K_Clamp_Highlights.glsl;~~/shaders/Anime4K/Anime4K_Restore_CNN_M.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_M.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x2.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x4.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_S.glsl;~~/shaders/CfL/CfL_Prediction_Lite.glsl"

[shader-highend]
profile-desc=高階神經網路（ArtCNN_C4F32 + CfL + SSimDownscaler_RT）
linear-downscaling=no
glsl-shaders="~~/shaders/ArtCNN/ArtCNN_C4F32.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl"
"""

INPUT_SHADERS_CONF = """# ========================================================================
# mpv GLSL 著色器切換＆即時調參快捷鍵範本（預設不會覆蓋你的 input.conf）
# 使用方式（任選一種）：
#   1) 把下方想用的行複製貼進 portable_config\\input.conf
#   2) 或啟動時加參數測試：mpv --input-conf="~~/input-shaders.conf" "影片.mkv"
# 驗證效果：播放中按 Shift+I 再按 2，可看到活躍的 GLSL Pass 與耗時。
# ========================================================================

# Ctrl+0：清空所有 GLSL Shader（回歸原始畫面）
Ctrl+0 no-osd change-list glsl-shaders clr ""; show-text "GLSL Shaders: 已清空（原始輸出）"

# Ctrl+1：內顯輕量（CfL_Prediction_Lite + CAS-scaled）
Ctrl+1 no-osd change-list glsl-shaders set "~~/shaders/CfL/CfL_Prediction_Lite.glsl;~~/shaders/AMD/CAS-scaled.glsl"; show-text "Shader [1]: 內顯輕量 (CfL_Lite + CAS)"

# Ctrl+2：寫實超分＋銳化（FSRCNNX_x2_8-0-4-1 + CfL_Prediction + SSimDownscaler_RT + adaptive-sharpen_RT）
Ctrl+2 no-osd change-list glsl-shaders set "~~/shaders/FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl;~~/shaders/Adaptive_sharpen/adaptive-sharpen_RT.glsl"; show-text "Shader [2]: 寫實超分 + 銳化 (FSRCNNX + CfL + SSimDown + AdaptiveSharpen_RT)"

# Ctrl+3：動畫超分（Anime4K Mode A 成套鏈）
Ctrl+3 no-osd change-list glsl-shaders set "~~/shaders/Anime4K/Anime4K_Clamp_Highlights.glsl;~~/shaders/Anime4K/Anime4K_Restore_CNN_M.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_M.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x2.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x4.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_S.glsl"; show-text "Shader [3]: 動畫超分 (Anime4K CNN_M)"

# Ctrl+4：高階神經網路（ArtCNN_C4F32 + CfL_Prediction + SSimDownscaler_RT）
Ctrl+4 no-osd change-list glsl-shaders set "~~/shaders/ArtCNN/ArtCNN_C4F32.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl"; show-text "Shader [4]: 高階神經網路 (ArtCNN_C4F32 + CfL + SSimDown)"

# --- 以下需搭配 scripts/input_plus.lua 與 vo=gpu-next ---
# Alt+g：按住暫時關閉全部 GLSL、放開恢復（快速 A/B 對比）
Alt+g script-binding input_plus/glsl_hold

# Ctrl+Alt+Up / Down：即時調整 adaptive-sharpen_RT 銳化強度 STR (步進 +/-0.1，預設 1.0，範圍 0.0~2.0)
Ctrl+Alt+Up   repeatable script-message glsl-param add adaptive-sharpen_RT STR  0.1 1.0 0.0 2.0
Ctrl+Alt+Down repeatable script-message glsl-param add adaptive-sharpen_RT STR -0.1 1.0 0.0 2.0

# Ctrl+Alt+Right / Left：即時調整 CAS-scaled 銳化強度 Sharpness (步進 +/-0.1，預設 0.0，範圍 0.0~1.0)
Ctrl+Alt+Right repeatable script-message glsl-param add CAS-scaled Sharpness  0.1 0.0 0.0 1.0
Ctrl+Alt+Left  repeatable script-message glsl-param add CAS-scaled Sharpness -0.1 0.0 0.0 1.0

# F2：開啟控制台預填原生 glsl-shader-opts 指令
F2 script-message-to console type "change-list glsl-shader-opts append "
"""

INPUT_SHADERS_CONF_NO_INPUT_PLUS = """# ========================================================================
# mpv GLSL 著色器切換快捷鍵範本（預設不會覆蓋你的 input.conf）
# 使用方式（任選一種）：
#   1) 把下方想用的行複製貼進 portable_config\\input.conf
#   2) 或啟動時加參數測試：mpv --input-conf="~~/input-shaders.conf" "影片.mkv"
# 驗證效果：播放中按 Shift+I 再按 2，可看到活躍的 GLSL Pass 與耗時。
# ========================================================================

# Ctrl+0：清空所有 GLSL Shader（回歸原始畫面）
Ctrl+0 no-osd change-list glsl-shaders clr ""; show-text "GLSL Shaders: 已清空（原始輸出）"

# Ctrl+1：內顯輕量（CfL_Prediction_Lite + CAS-scaled）
Ctrl+1 no-osd change-list glsl-shaders set "~~/shaders/CfL/CfL_Prediction_Lite.glsl;~~/shaders/AMD/CAS-scaled.glsl"; show-text "Shader [1]: 內顯輕量 (CfL_Lite + CAS)"

# Ctrl+2：寫實超分＋銳化（FSRCNNX_x2_8-0-4-1 + CfL_Prediction + SSimDownscaler_RT + adaptive-sharpen_RT）
Ctrl+2 no-osd change-list glsl-shaders set "~~/shaders/FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl;~~/shaders/Adaptive_sharpen/adaptive-sharpen_RT.glsl"; show-text "Shader [2]: 寫實超分 + 銳化 (FSRCNNX + CfL + SSimDown + AdaptiveSharpen_RT)"

# Ctrl+3：動畫超分（Anime4K Mode A 成套鏈）
Ctrl+3 no-osd change-list glsl-shaders set "~~/shaders/Anime4K/Anime4K_Clamp_Highlights.glsl;~~/shaders/Anime4K/Anime4K_Restore_CNN_M.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_M.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x2.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x4.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_S.glsl"; show-text "Shader [3]: 動畫超分 (Anime4K CNN_M)"

# Ctrl+4：高階神經網路（ArtCNN_C4F32 + CfL_Prediction + SSimDownscaler_RT）
Ctrl+4 no-osd change-list glsl-shaders set "~~/shaders/ArtCNN/ArtCNN_C4F32.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl"; show-text "Shader [4]: 高階神經網路 (ArtCNN_C4F32 + CfL + SSimDown)"

# F2：開啟控制台預填原生 glsl-shader-opts 指令
F2 script-message-to console type "change-list glsl-shader-opts append "

# --- 以下快捷鍵需選配 scripts/input_plus.lua 與 vo=gpu-next ---
# [注意] 公開散佈壓縮包已排除上游未明確授權 (UNLICENSED) 的 scripts/input_plus.lua；
#        若要在自己電腦使用下列按鍵對比／微調功能，請先於 PowerShell 執行
#        .\\Sync-MpvShaders.ps1 補裝 input_plus.lua 後再取消下方註解：
# Alt+g script-binding input_plus/glsl_hold
# Ctrl+Alt+Up   repeatable script-message glsl-param add adaptive-sharpen_RT STR  0.1 1.0 0.0 2.0
# Ctrl+Alt+Down repeatable script-message glsl-param add adaptive-sharpen_RT STR -0.1 1.0 0.0 2.0
# Ctrl+Alt+Right repeatable script-message glsl-param add CAS-scaled Sharpness  0.1 0.0 0.0 1.0
# Ctrl+Alt+Left  repeatable script-message glsl-param add CAS-scaled Sharpness -0.1 0.0 0.0 1.0
"""

SHADER_REPO_LICENSES: list[tuple[str, str, str, str, str]] = [
    ("Artoriuz", "glsl-chroma-from-luma-prediction", "main", "MIT", "Artoriuz-glsl-chroma-from-luma-prediction-MIT.txt"),
    ("Artoriuz", "glsl-joint-bilateral", "main", "MIT", "Artoriuz-glsl-joint-bilateral-MIT.txt"),
    ("Artoriuz", "glsl-pixel-clipper", "main", "MIT", "Artoriuz-glsl-pixel-clipper-MIT.txt"),
    ("Artoriuz", "ArtCNN", "main", "MIT", "Artoriuz-ArtCNN-MIT.txt"),
    ("funnyplanter", "CuNNy", "master", "LGPL-3.0-or-later", "funnyplanter-CuNNy-LGPL-3.0-or-later.txt"),
    ("igv", "FSRCNN-TensorFlow", "master", "GPL-3.0-only", "igv-FSRCNN-TensorFlow-repo-GPL-3.0-only.txt"),
    ("bloc97", "Anime4K", "master", "MIT", "bloc97-Anime4K-MIT.txt"),
]

GIST_LICENSE_FILES: dict[str, tuple[str, str]] = {
    "KrigBilateral": ("LGPL-3.0-or-later", "igv-KrigBilateral-LGPL-3.0-or-later.txt"),
    "FSR": ("MIT", "agyild-AMD-FSR-MIT.txt"),
    "CAS-scaled": ("MIT", "agyild-AMD-CAS-MIT.txt"),
    "NVScaler": ("MIT", "agyild-NVIDIA-NVScaler-MIT.txt"),
    "SSimSuperRes_RT": ("LGPL-3.0-or-later", "igv-SSimSuperRes-LGPL-3.0-or-later.txt"),
    "SSimDownscaler_RT": ("LGPL-3.0-or-later", "igv-SSimDownscaler-LGPL-3.0-or-later.txt"),
    "adaptive-sharpen_RT": ("BSD-2-Clause", "igv-adaptive-sharpen-BSD-2-Clause.txt"),
}


def extract_gist_license_header(raw_text: str) -> str:
    norm = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for ln in norm.splitlines():
        if ln.startswith("//") and not ln.startswith("//!"):
            out.append(ln)
        else:
            break
    if not out:
        raise ValueError("Missing leading // copyright/license comment header in Gist source")
    return "\n".join(out) + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def sha256_file_safe(path: Path) -> str | None:
    if not path.is_file():
        return None
    return sha256_bytes(path.read_bytes())


def normalize_lf_bytes(data: bytes) -> bytes:
    txt = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    txt = txt.replace("\r\n", "\n").replace("\r", "\n")
    if not txt.endswith("\n"):
        txt += "\n"
    return txt.encode("utf-8")


def write_exact_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def write_utf8_no_bom_lf(path: Path, text: str) -> None:
    lf = text.replace("\r\n", "\n").replace("\r", "\n")
    if not lf.endswith("\n"):
        lf += "\n"
    write_exact_bytes(path, lf.encode("utf-8"))


def resolve_safe_subpath(base_dir: Path, rel_path: str) -> Path:
    if not rel_path or "\x00" in rel_path:
        raise ValueError(f"Invalid empty or NUL-containing relative path: {rel_path!r}")
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/") or ":" in norm:
        raise ValueError(f"Blocked non-relative path: {rel_path}")
    parts = [p for p in norm.split("/") if p]
    if any(p == ".." for p in parts):
        raise ValueError(f"Blocked parent directory traversal in path: {rel_path}")
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / Path(*parts)).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(f"Blocked unsafe path outside {base_resolved}: {rel_path}") from exc
    if candidate == base_resolved:
        raise ValueError(f"Blocked empty subpath equal to base directory: {rel_path}")
    return candidate


def apply_local_rt_patch(patch_id: str, raw_text: str) -> tuple[bool, str, str]:
    norm = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    hook_idx = norm.find("//!HOOK")
    if hook_idx < 0:
        return False, norm, "Missing //!HOOK marker"

    if patch_id in ("ssim-thr-0.0", "ssim-thr-0.5"):
        default_val = "0.0" if patch_id == "ssim-thr-0.0" else "0.5"
        rx = re.compile(r"^(#define\s+oversharp\s+)([0-9]+(?:\.[0-9]+)?)(.*)$", re.M)
        if not rx.search(norm):
            return False, norm, "Missing '#define oversharp' pattern"
        param_hdr = f"//!PARAM THR\n//!TYPE float\n//!MINIMUM 0.0\n//!MAXIMUM 1.0\n{default_val}\n\n"
        patched = norm[:hook_idx] + param_hdr + norm[hook_idx:]
        patched = rx.sub(r"\g<1>THR\g<3>", patched, count=1)
        return True, patched, f"OK (THR 0.0..1.0, default {default_val})"

    if patch_id == "adaptive-sharpen-str":
        rx = re.compile(r"^(#define\s+curve_height\s+)([0-9]+(?:\.[0-9]+)?)(.*)$", re.M)
        if not rx.search(norm):
            return False, norm, "Missing '#define curve_height' pattern"
        param_hdr = "//!PARAM STR\n//!TYPE float\n//!MINIMUM 0.0\n//!MAXIMUM 2.0\n1.0\n\n"
        patched = norm[:hook_idx] + param_hdr + norm[hook_idx:]
        patched = rx.sub(r"\g<1>STR\g<3>", patched, count=1)
        return True, patched, "OK (STR 0.0..2.0, default 1.0)"

    return False, norm, f"Unknown PatchId: {patch_id}"


class HttpClient:
    def __init__(self, token: str = "") -> None:
        self.headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        }
        if token.strip():
            self.headers["Authorization"] = f"Bearer {token.strip()}"
        self.branch_sha_cache: dict[str, str | None] = {}
        self.release_cache: dict[str, tuple[str, list[tuple[str, str]]]] = {}
        self.gist_cache: dict[str, dict] = {}

    def fetch_bytes(self, url: str, accept: str | None = None, timeout: int = 45) -> tuple[bytes, str]:
        if url.startswith("https://api.github.com/"):
            hdrs = dict(self.headers)
            if accept:
                hdrs["Accept"] = accept
        else:
            hdrs = {
                "User-Agent": USER_AGENT,
                "Accept": accept or "*/*",
            }
        last_exc: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(url, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return resp.read(), resp.geturl()
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code != 429 and exc.code < 500:
                    raise
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = exc
            if attempt < 2:
                time.sleep(attempt + 1)
        assert last_exc is not None
        raise last_exc

    def fetch_json(self, url: str, timeout: int = 30) -> dict:
        data, _ = self.fetch_bytes(url, timeout=timeout)
        return json.loads(data.decode("utf-8"))

    def git_remote_ref_sha(self, git_url: str, ref: str = "HEAD") -> str | None:
        key = f"{git_url}|{ref}"
        if key in self.branch_sha_cache:
            return self.branch_sha_cache[key]

        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        target_refs = ["HEAD"] if (not ref or ref == "HEAD") else [f"refs/heads/{ref}"]
        for candidate_ref in target_refs + (["HEAD"] if ref and ref != "HEAD" else []):
            try:
                res = subprocess.run(
                    ["git", "ls-remote", git_url, candidate_ref],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=25,
                )
            except (subprocess.TimeoutExpired, OSError):
                continue
            if res.returncode == 0 and res.stdout:
                for ln in res.stdout.splitlines():
                    if re.match(r"^[0-9a-fA-F]{12,40}\s+", ln):
                        sha = ln.split()[0][:12].lower()
                        self.branch_sha_cache[key] = sha
                        return sha
        self.branch_sha_cache[key] = None
        return None

    def get_github_branch_sha(self, owner: str, repo: str, branch: str = "HEAD") -> str:
        git_url = f"https://github.com/{owner}/{repo}.git"
        fast_sha = self.git_remote_ref_sha(git_url, branch)
        if fast_sha:
            return fast_sha

        key = f"api:{owner}/{repo}@{branch}"
        if key not in self.branch_sha_cache:
            try:
                info = self.fetch_json(f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}")
                sha = str(info.get("sha") or "unknown")[:12]
                self.branch_sha_cache[key] = sha
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    raise RuntimeError(
                        f"GitHub API rate limit reached querying {owner}/{repo}@{branch}. "
                        "Pass --github-token or set GITHUB_TOKEN."
                    ) from exc
                raise
        return self.branch_sha_cache[key] or "unknown"

    def resolve_latest_release(self, owner: str, repo: str) -> tuple[str, list[tuple[str, str]]]:
        """Resolve latest GitHub release tag and .zip/.glsl assets without API calls when possible."""
        key = f"{owner}/{repo}"
        if key in self.release_cache:
            return self.release_cache[key]

        latest_url = f"https://github.com/{owner}/{repo}/releases/latest"
        try:
            _, final_url = self.fetch_bytes(latest_url, accept="text/html", timeout=30)
            m = re.search(r"/releases/tag/([^/?#]+)", final_url)
            if m:
                tag = urllib.request.unquote(m.group(1))
                exp_url = f"https://github.com/{owner}/{repo}/releases/expanded_assets/{m.group(1)}"
                exp_bytes, _ = self.fetch_bytes(exp_url, accept="text/html", timeout=30)
                exp_html = exp_bytes.decode("utf-8", errors="replace")
                assets: list[tuple[str, str]] = []
                prefix = f"/{owner}/{repo}/releases/download/"
                for href in re.findall(r'href="([^"]+)"', exp_html):
                    href_clean = html.unescape(href)
                    if prefix in href_clean:
                        full = href_clean if href_clean.startswith("http") else f"https://github.com{href_clean}"
                        name = urllib.request.unquote(full.rsplit("/", 1)[-1].split("?")[0])
                        if all(a[0] != name for a in assets):
                            assets.append((name, full))
                if assets:
                    self.release_cache[key] = (tag, assets)
                    return tag, assets
        except Exception:
            pass

        rel = self.fetch_json(f"https://api.github.com/repos/{owner}/{repo}/releases/latest")
        tag = str(rel.get("tag_name") or "release")
        assets = [
            (str(a["name"]), str(a["browser_download_url"]))
            for a in rel.get("assets", [])
            if a.get("name") and a.get("browser_download_url")
        ]
        self.release_cache[key] = (tag, assets)
        return tag, assets

    def get_gist_latest(self, gist_id: str) -> dict:
        if gist_id not in self.gist_cache:
            self.gist_cache[gist_id] = self.fetch_json(f"https://api.github.com/gists/{gist_id}")
        return self.gist_cache[gist_id]


def parse_glsl_metadata(shaders_dir: Path) -> dict[str, dict]:
    parsed: dict[str, dict] = {}
    if not shaders_dir.is_dir():
        return parsed
    param_re = re.compile(r"(?ms)^//!PARAM\s+(\S+)\s*\r?\n(?://![^\r\n]*\r?\n)*[ \t]*([^\r\n/]+)")
    hook_re = re.compile(r"^//!HOOK\s+(\S+)", re.M)
    compute_re = re.compile(r"^//!COMPUTE\b", re.M)
    for glsl_path in sorted(shaders_dir.rglob("*.glsl")):
        rel = glsl_path.relative_to(shaders_dir).as_posix()
        txt = glsl_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
        hooks: list[str] = []
        for h in hook_re.findall(txt):
            if h not in hooks:
                hooks.append(h)
        params = [f"{m.group(1).strip()}={m.group(2).strip()}" for m in param_re.finditer(txt)]
        parsed[rel] = {
            "Hooks": ", ".join(hooks),
            "Params": "; ".join(params),
            "Compute": bool(compute_re.search(txt)),
        }
    return parsed


def sparse_clone_playkit() -> tuple[tempfile.TemporaryDirectory[str], Path, str, list[tuple[str, str]]]:
    tmp = tempfile.TemporaryDirectory(prefix="ffplaykit_")
    repo_dir = Path(tmp.name) / "mpv_PlayKit"
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    subprocess.run(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "--branch",
            "main",
            "--filter=blob:none",
            "--no-checkout",
            "https://github.com/hooke007/mpv_PlayKit.git",
            str(repo_dir),
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo_dir),
            "sparse-checkout",
            "init",
            "--no-cone",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo_dir),
            "sparse-checkout",
            "set",
            "/portable_config/shaders/",
            "/portable_config/scripts/input_plus.lua",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo_dir),
            "checkout",
            "HEAD",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    head_res = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "--short=12", "HEAD"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    head_sha = head_res.stdout.strip()[:12].lower()

    tree_res = subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "core.quotepath=false", "ls-tree", "-r", "HEAD", "portable_config/shaders"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    blobs: list[tuple[str, str]] = []
    for ln in tree_res.stdout.splitlines():
        m = re.match(r"^\d+\s+blob\s+([0-9a-fA-F]+)\s+(.+)$", ln)
        if not m:
            continue
        blob_sha, rel_repo = m.group(1).lower(), m.group(2)
        if rel_repo.startswith("portable_config/shaders/") and rel_repo.endswith(".glsl") and len(rel_repo.split("/")) >= 4:
            blobs.append((rel_repo, blob_sha))
    return tmp, repo_dir, head_sha, blobs


def run_sync(args: argparse.Namespace) -> int:
    mpv_dir = args.mpv_dir.resolve()
    portable_dir = mpv_dir / "portable_config"
    shaders_dir = portable_dir / "shaders"
    scripts_dir = portable_dir / "scripts"
    lock_path = portable_dir / "shaders-lock.json"

    client = HttpClient(args.github_token or os.environ.get("GITHUB_TOKEN", ""))

    prev_lock: dict[str, dict] = {}
    prev_radar: dict[str, dict] = {}
    if lock_path.is_file():
        try:
            old_data = json.loads(lock_path.read_text(encoding="utf-8").lstrip("\ufeff"))
            if isinstance(old_data.get("items"), dict):
                prev_lock = old_data["items"]
            if isinstance(old_data.get("upstream_radar"), dict):
                prev_radar = old_data["upstream_radar"]
        except Exception:
            print("[WARN] Existing shaders-lock.json could not be parsed cleanly; treating as fresh state.")

    new_lock_items: dict[str, dict] = {}
    catalog_rows: list[dict[str, str]] = []
    gist_license_headers: dict[str, str] = {}
    release_asset_headers: dict[str, str] = {}
    repo_license_lookup = {f"{owner}/{repo}": fname for owner, repo, _br, _spdx, fname in SHADER_REPO_LICENSES}
    cnt_up_to_date = 0
    cnt_updated = 0
    cnt_new = 0
    cnt_failed = 0
    cnt_rt_patched = 0
    cnt_rt_warn = 0

    def record_item(
        lock_key: str,
        target_path: Path,
        upstream_rev: str,
        payload_bytes: bytes | None,
        source_label: str,
        license_name: str,
        rt_patched: bool,
        git_blob_sha: str | None = None,
    ) -> str:
        nonlocal cnt_new, cnt_updated, cnt_up_to_date
        local_sha = sha256_file_safe(target_path)
        prev_e = prev_lock.get(lock_key) or {}
        prev_rev = str(prev_e.get("upstream_rev") or "")
        prev_sha = str(prev_e.get("sha256") or "")

        if payload_bytes is not None:
            new_sha = sha256_bytes(payload_bytes)
            if local_sha is None:
                status = "NEW"
                cnt_new += 1
            elif local_sha == new_sha and prev_rev == upstream_rev:
                status = "UP-TO-DATE"
                cnt_up_to_date += 1
            else:
                status = "UPDATED"
                cnt_updated += 1
            if not args.check_only:
                write_exact_bytes(target_path, payload_bytes)
            final_sha: str | None = local_sha if (args.check_only and local_sha is not None) else new_sha
        else:
            if local_sha is None:
                status = "NEW"
                cnt_new += 1
            elif prev_rev == upstream_rev and prev_sha == local_sha:
                status = "UP-TO-DATE"
                cnt_up_to_date += 1
            else:
                status = "UPDATE-AVAILABLE"
                cnt_updated += 1
            final_sha = local_sha

        entry: dict[str, object] = {
            "target": lock_key,
            "upstream_rev": upstream_rev,
            "sha256": final_sha,
            "source": source_label,
            "license": license_name,
            "rt_patched": rt_patched,
        }
        if git_blob_sha is not None:
            entry["git_blob_sha"] = git_blob_sha
        new_lock_items[lock_key] = entry
        return status

    print(f"=== sync_mpv_shaders (Mode={args.mode}, CheckOnly={args.check_only}, Target={portable_dir}) ===")

    # Check if we will use PlayKit sparse clone (Hybrid+families or PlayKit mode or input_plus.lua)
    target_families: list[str] = []
    if args.playkit_families:
        for chunk in args.playkit_families:
            for part in chunk.split(","):
                p = part.strip()
                if p:
                    target_families.append(p)
    elif args.mode == "PlayKit":
        target_families = ["Adaptive_sharpen", "AMD", "ArtCNN", "Anime4K", "CfL", "CuNNy", "FSRCNNX", "SSim"]

    playkit_tmp: tempfile.TemporaryDirectory[str] | None = None
    playkit_repo: Path | None = None
    playkit_head: str | None = None
    playkit_blobs: list[tuple[str, str]] = []

    try:
        need_playkit_repo = (len(target_families) > 0) or (not args.skip_input_plus)
        if need_playkit_repo:
            if len(target_families) > 0:
                try:
                    playkit_tmp, playkit_repo, playkit_head, playkit_blobs = sparse_clone_playkit()
                    print(f"  [UPSTREAM] hooke007/mpv_PlayKit (main): {playkit_head} ({len(playkit_blobs)} .glsl blobs)")
                except Exception as exc:
                    print(f"  [WARN] Could not clone hooke007/mpv_PlayKit: {exc}")
            if not playkit_head:
                try:
                    playkit_head = client.get_github_branch_sha("hooke007", "mpv_PlayKit", "main")
                    print(f"  [UPSTREAM] hooke007/mpv_PlayKit (main): {playkit_head}")
                except Exception as exc:
                    print(f"  [WARN] Could not query hooke007/mpv_PlayKit HEAD: {exc}")

        # 1. Official & Hybrid curated upstream manifest + Anime4K
        if args.mode in ("Hybrid", "Official"):
            print("\n--- 1. 原作者官方精選 GLSL（含本地 _RT 自動補丁）---")
            for item in OFFICIAL_MANIFEST:
                rel = item["TargetRel"]
                full_path = resolve_safe_subpath(shaders_dir, rel)
                try:
                    rev = ""
                    raw_url = ""
                    raw_bytes = b""
                    kind = item["SourceKind"]
                    if kind == "GitHubFile":
                        rev = client.get_github_branch_sha(item["Owner"], item["Repo"], item["Branch"])
                        raw_url = item["RawUrl"]
                        raw_bytes, _ = client.fetch_bytes(raw_url)
                    elif kind == "ReleaseAsset":
                        rev, assets = client.resolve_latest_release(item["Owner"], item["Repo"])
                        match_asset = next((url for name, url in assets if name == item["AssetName"]), None)
                        if not match_asset:
                            raise RuntimeError(f"Asset {item['AssetName']} not found in {item['Owner']}/{item['Repo']} latest release")
                        raw_url = match_asset
                        raw_bytes, _ = client.fetch_bytes(raw_url)
                    elif kind == "Gist":
                        gist_git = f"https://gist.github.com/{item['GistId']}.git"
                        fast_rev = client.git_remote_ref_sha(gist_git, "HEAD")
                        if fast_rev and item.get("GistOwner"):
                            rev = fast_rev
                            raw_url = f"https://gist.githubusercontent.com/{item['GistOwner']}/{item['GistId']}/raw/{item['GistFile']}"
                            raw_bytes, _ = client.fetch_bytes(raw_url)
                        else:
                            gist = client.get_gist_latest(item["GistId"])
                            hist = gist.get("history") or []
                            ver = str(hist[0].get("version", "gist")) if hist else "gist"
                            rev = ver[:12]
                            gf = (gist.get("files") or {}).get(item["GistFile"])
                            if not gf:
                                raise RuntimeError(f"Gist file {item['GistFile']} not found in {item['GistId']}")
                            raw_url = str(gf["raw_url"])
                            raw_bytes, _ = client.fetch_bytes(raw_url)

                    raw_upstream_txt = raw_bytes.decode("utf-8", errors="replace")
                    if item["SourceKind"] == "Gist" and item["Id"] in GIST_LICENSE_FILES:
                        gist_license_headers[item["Id"]] = extract_gist_license_header(raw_upstream_txt)
                    elif item["SourceKind"] == "ReleaseAsset" and item.get("Repo") == "FSRCNN-TensorFlow":
                        if "igv-FSRCNNX-shaders-LGPL-3.0-or-later.txt" not in release_asset_headers:
                            release_asset_headers["igv-FSRCNNX-shaders-LGPL-3.0-or-later.txt"] = extract_gist_license_header(raw_upstream_txt)

                    rt_patched = False
                    rt_note = ""
                    patch_id = item.get("LocalRtPatch", "")
                    if not args.no_local_rt_patch and patch_id:
                        applied, patched_txt, reason = apply_local_rt_patch(patch_id, raw_upstream_txt)
                        if applied:
                            rt_patched = True
                            cnt_rt_patched += 1
                            rt_note = " [local-RT]"
                            raw_bytes = normalize_lf_bytes(patched_txt.encode("utf-8"))
                        else:
                            cnt_rt_warn += 1
                            rt_note = f" [WARN: RT patch skipped: {reason}]"
                            print(f"  [WARN] {item['Id']}: {reason}; keeping clean unpatched upstream shader.")
                            raw_bytes = normalize_lf_bytes(raw_bytes)
                    else:
                        raw_bytes = normalize_lf_bytes(raw_bytes)

                    status = record_item(rel, full_path, rev, raw_bytes, raw_url, item["License"], rt_patched)
                    print(f"  [{status:<10}] {rel:<38} rev={rev}{rt_note}")
                    src_label = f"{item['Owner']}/{item['Repo']}" if "Owner" in item else f"gist:{item['GistId']}"
                    if "Owner" in item:
                        src_url = f"https://github.com/{item['Owner']}/{item['Repo']}"
                        if item.get("Repo") == "FSRCNN-TensorFlow":
                            lic_file = "igv-FSRCNNX-shaders-LGPL-3.0-or-later.txt"
                        else:
                            lic_file = repo_license_lookup.get(src_label, "")
                    else:
                        src_url = f"https://gist.github.com/{item['GistOwner']}/{item['GistId']}"
                        lic_file = GIST_LICENSE_FILES.get(item["Id"], ("", ""))[1]
                    catalog_rows.append(
                        {
                            "RelPath": rel,
                            "Category": item["Category"],
                            "GpuTier": item["GpuTier"],
                            "Deps": item["Deps"],
                            "Desc": item["Desc"],
                            "License": item["License"],
                            "Source": src_label,
                            "SourceUrl": src_url,
                            "LicenseFile": lic_file,
                            "Rev": rev,
                        }
                    )
                except Exception as exc:
                    cnt_failed += 1
                    print(f"  [FAILED    ] {rel:<38} {exc}")

            # Anime4K curated subset from bloc97/Anime4K latest release ZIP
            try:
                a4k_tag, a4k_assets = client.resolve_latest_release("bloc97", "Anime4K")
                a4k_zip_url = next((url for name, url in a4k_assets if name.lower().endswith(".zip")), None)
                if not a4k_zip_url:
                    raise RuntimeError("No .zip asset in bloc97/Anime4K latest release")

                need_zip_fetch = True
                if args.check_only:
                    all_match = True
                    for wf in ANIME4K_FILES:
                        rel_key = f"Anime4K/{wf}"
                        fp = resolve_safe_subpath(shaders_dir, rel_key)
                        l_sha = sha256_file_safe(fp)
                        pe = prev_lock.get(rel_key) or {}
                        if l_sha is None or pe.get("upstream_rev") != a4k_tag or pe.get("sha256") != l_sha:
                            all_match = False
                            break
                    if all_match:
                        need_zip_fetch = False

                extracted_map: dict[str, bytes] = {}
                if need_zip_fetch:
                    zip_bytes, _ = client.fetch_bytes(a4k_zip_url, accept="application/octet-stream", timeout=90)
                    wanted_set = set(ANIME4K_FILES)
                    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                        for info in zf.infolist():
                            if info.is_dir() or info.filename.startswith("__MACOSX/"):
                                continue
                            leaf = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
                            if leaf in wanted_set and leaf not in extracted_map:
                                extracted_map[leaf] = normalize_lf_bytes(zf.read(info.filename))

                for wf in ANIME4K_FILES:
                    rel_key = f"Anime4K/{wf}"
                    fp = resolve_safe_subpath(shaders_dir, rel_key)
                    payload = extracted_map.get(wf)
                    status = record_item(rel_key, fp, a4k_tag, payload, a4k_zip_url, "MIT", False)
                    if wf.endswith("_L.glsl"):
                        gpu = "中高階獨顯"
                    elif wf.endswith("_M.glsl"):
                        gpu = "強內顯 / 中階獨顯"
                    else:
                        gpu = "內顯 iGPU"
                    if "Clamp_Highlights" in wf:
                        desc = "抑制動畫高光過沖振鈴（建議放鏈首）"
                    elif "Restore_CNN" in wf:
                        desc = "動畫線條去壓縮模糊與偽影修復（需與 Upscale 成套掛載）"
                    elif "Upscale_CNN" in wf:
                        desc = "Anime4K CNN 2x 線條放大"
                    elif "AutoDownscalePre" in wf:
                        desc = "兩次 2x 放大之間自動預縮放輔助"
                    else:
                        desc = "Anime4K 動畫著色器"
                    print(f"  [{status:<10}] {rel_key:<38} tag={a4k_tag}")
                    catalog_rows.append(
                        {
                            "RelPath": rel_key,
                            "Category": "2D 動畫超分 (Anime4K)",
                            "GpuTier": gpu,
                            "Deps": "需照 Clamp -> Restore -> Upscale 順序成套掛載",
                            "Desc": desc,
                            "License": "MIT",
                            "Source": "bloc97/Anime4K",
                            "SourceUrl": "https://github.com/bloc97/Anime4K",
                            "LicenseFile": "bloc97-Anime4K-MIT.txt",
                            "Rev": a4k_tag,
                        }
                    )
            except Exception as exc:
                cnt_failed += 1
                print(f"  [FAILED    ] Anime4K ZIP                            {exc}")

        # 2. PlayKit family sync (PlayKit mode OR Hybrid + --playkit-families)
        if target_families:
            print(f"\n--- 2. hooke007/mpv_PlayKit 家族同步 ({', '.join(target_families)}) ---")
            try:
                if not playkit_blobs:
                    tree_res = client.fetch_json("https://api.github.com/repos/hooke007/mpv_PlayKit/git/trees/main?recursive=1")
                    playkit_blobs = [
                        (str(it["path"]), str(it["sha"]).lower())
                        for it in tree_res.get("tree", [])
                        if it.get("type") == "blob"
                        and str(it.get("path", "")).startswith("portable_config/shaders/")
                        and str(it.get("path", "")).endswith(".glsl")
                        and len(str(it.get("path", "")).split("/")) >= 4
                    ]

                want_all = "ALL" in target_families
                fam_lookup = {f.lower() for f in target_families}
                matched = [
                    (repo_rel, bsha)
                    for repo_rel, bsha in playkit_blobs
                    if want_all or (repo_rel.split("/")[2].lower() in fam_lookup)
                ]
                rev = playkit_head or "main"
                for repo_rel, blob_sha in matched:
                    rel_under_shaders = repo_rel[len("portable_config/shaders/") :]
                    dest_rel = f"PlayKit/{rel_under_shaders}" if args.mode == "Hybrid" else rel_under_shaders
                    dest_full = resolve_safe_subpath(shaders_dir, dest_rel)
                    raw_url = f"https://raw.githubusercontent.com/hooke007/mpv_PlayKit/main/{repo_rel}"

                    prev_e = prev_lock.get(dest_rel) or {}
                    local_sha = sha256_file_safe(dest_full)
                    need_write = True
                    if local_sha is not None and prev_e.get("git_blob_sha") == blob_sha and prev_e.get("sha256") == local_sha:
                        need_write = False

                    if need_write:
                        if playkit_repo is not None and (playkit_repo / repo_rel).is_file():
                            raw_bytes = (playkit_repo / repo_rel).read_bytes()
                        else:
                            raw_bytes, _ = client.fetch_bytes(raw_url)
                        payload = normalize_lf_bytes(raw_bytes)
                        record_item(dest_rel, dest_full, rev, payload, raw_url, "PlayKit (see file header)", False, git_blob_sha=blob_sha)
                    else:
                        cnt_up_to_date += 1
                        new_lock_items[dest_rel] = {
                            "target": dest_rel,
                            "upstream_rev": rev,
                            "sha256": local_sha,
                            "git_blob_sha": blob_sha,
                            "source": raw_url,
                            "license": "PlayKit (see file header)",
                            "rt_patched": False,
                        }

                    fam_name = repo_rel.split("/")[2]
                    gpu_guess = (
                        "中階~高階獨顯"
                        if fam_name in {"ACNet", "AiUpscale", "Ani", "CuNNy", "ArtCNN", "ESPCN", "ESRGAN", "RAISR", "SESR", "SPAN"}
                        else "內顯 iGPU / 入門獨顯"
                    )
                    if dest_rel.endswith("_RT.glsl"):
                        deps_note = "PlayKit _RT 參數版，需 vo=gpu-next"
                    elif dest_rel.endswith("_vk.glsl"):
                        deps_note = "需 gpu-api=vulkan"
                    else:
                        deps_note = "詳見檔頭 //!HOOK 與 PlayKit 4_GLSL Wiki"
                    catalog_rows.append(
                        {
                            "RelPath": dest_rel,
                            "Category": f"PlayKit ({fam_name})",
                            "GpuTier": gpu_guess,
                            "Deps": deps_note,
                            "Desc": f"mpv_PlayKit {fam_name} 家族",
                            "License": "見檔頭授權",
                            "Source": "hooke007/mpv_PlayKit",
                            "Rev": rev,
                        }
                    )
                print(f"  PlayKit 掃描完成：符合 {len(matched)} 支（總計 NEW={cnt_new}, UPDATED={cnt_updated}, UP-TO-DATE={cnt_up_to_date}）")
            except Exception as exc:
                cnt_failed += 1
                print(f"  [FAILED    ] PlayKit tree sync                      {exc}")

        # 3. Helper script: input_plus.lua
        if not args.skip_input_plus:
            print("\n--- 3. 輔助調參腳本 input_plus.lua ---")
            ip_rel = "scripts/input_plus.lua"
            ip_repo_rel = "portable_config/scripts/input_plus.lua"
            ip_full = resolve_safe_subpath(scripts_dir, "input_plus.lua")
            ip_url = "https://raw.githubusercontent.com/hooke007/mpv_PlayKit/main/portable_config/scripts/input_plus.lua"
            try:
                rev = playkit_head or "main"
                if playkit_repo is not None and (playkit_repo / ip_repo_rel).is_file():
                    raw_ip = (playkit_repo / ip_repo_rel).read_bytes()
                else:
                    raw_ip, _ = client.fetch_bytes(ip_url)
                clean_ip = normalize_lf_bytes(raw_ip)
                status = record_item(ip_rel, ip_full, rev, clean_ip, ip_url, "mpv_PlayKit", False)
                print(f"  [{status:<10}] {ip_rel:<38} rev={rev}")
            except Exception as exc:
                cnt_failed += 1
                print(f"  [FAILED    ] {ip_rel:<38} {exc}")

        # 4. Optional Discussion #596 specialized shaders
        if args.include_596:
            print("\n--- 4. Discussion #596 未整合特化著色器檢查/同步 ---")
            for sp in SPECS_596:
                try:
                    sha596 = client.get_github_branch_sha(sp["Owner"], sp["Repo"], sp["Branch"])
                    tree596 = client.fetch_json(
                        f"https://api.github.com/repos/{sp['Owner']}/{sp['Repo']}/git/trees/{sp['Branch']}?recursive=1"
                    )
                    files596 = [
                        it for it in tree596.get("tree", [])
                        if it.get("type") == "blob" and re.search(r"\.(glsl|lua)$", str(it.get("path", "")))
                    ]
                    print(f"  [596 INFO  ] {sp['Name']} @ {sha596} ({len(files596)} .glsl/.lua files)")
                    for f5 in files596:
                        rel_key = f"{sp['SubDir']}/{f5['path']}"
                        dest = resolve_safe_subpath(shaders_dir, rel_key)
                        raw_url = f"https://raw.githubusercontent.com/{sp['Owner']}/{sp['Repo']}/{sp['Branch']}/{f5['path']}"
                        prev_e = prev_lock.get(rel_key) or {}
                        l_sha = sha256_file_safe(dest)
                        blob_sha = str(f5["sha"]).lower()
                        if l_sha is None or prev_e.get("git_blob_sha") != blob_sha or prev_e.get("sha256") != l_sha:
                            b, _ = client.fetch_bytes(raw_url)
                            payload = normalize_lf_bytes(b)
                            record_item(rel_key, dest, sha596, payload, raw_url, "See upstream repo", False, git_blob_sha=blob_sha)
                        else:
                            cnt_up_to_date += 1
                            new_lock_items[rel_key] = {
                                "target": rel_key,
                                "upstream_rev": sha596,
                                "sha256": l_sha,
                                "git_blob_sha": blob_sha,
                                "source": raw_url,
                                "license": "See upstream repo",
                                "rt_patched": False,
                            }
                    catalog_rows.append(
                        {
                            "RelPath": f"{sp['SubDir']}/*",
                            "Category": "#596 特化專案",
                            "GpuTier": "視用途（通常中階 GPU+）",
                            "Deps": sp["Deps"],
                            "Desc": sp["Desc"],
                            "License": "見上游",
                            "Source": f"{sp['Owner']}/{sp['Repo']}",
                            "Rev": sha596,
                        }
                    )
                except Exception as exc:
                    cnt_failed += 1
                    print(f"  [FAILED    ] {sp['Name']}: {exc}")
    finally:
        if playkit_tmp is not None:
            playkit_tmp.cleanup()

    # 5. Full Upstream Radar in parallel via git ls-remote
    print("\n--- 5. 全面上游原作者倉庫巡檢（涵蓋 PlayKit 全 39 家族與 #596）---")

    def query_radar_item(rs: dict[str, str]) -> tuple[str, str | None]:
        cur = client.git_remote_ref_sha(rs["GitUrl"], "HEAD")
        if not cur:
            try:
                m_gh = re.match(r"^https://github\.com/([^/]+)/([^/]+)$", rs["Url"])
                m_gist = re.match(r"^https://gist\.github\.com/[^/]+/([0-9a-fA-F]+)$", rs["Url"])
                if m_gh:
                    cur = client.get_github_branch_sha(m_gh.group(1), m_gh.group(2), "HEAD")
                elif m_gist:
                    gobj = client.get_gist_latest(m_gist.group(1))
                    hist = gobj.get("history") or []
                    if hist and hist[0].get("version"):
                        cur = str(hist[0]["version"])[:12].lower()
            except Exception:
                pass
        return rs["Id"], cur

    radar_cur: dict[str, str | None] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for rid, csha in ex.map(query_radar_item, UPSTREAM_RADAR):
            radar_cur[rid] = csha

    new_radar_lock: dict[str, dict] = {}
    radar_rows: list[dict[str, str]] = []
    radar_new = 0
    radar_updated = 0
    radar_up_to_date = 0
    radar_failed = 0

    for rs in UPSTREAM_RADAR:
        rid = rs["Id"]
        prev_r = prev_radar.get(rid) or {}
        prev_sha = str(prev_r.get("sha") or "")
        cur_sha = radar_cur.get(rid)

        if not cur_sha:
            r_status = "FAILED"
            radar_failed += 1
            cur_disp = prev_sha or "UNREACHABLE"
            print(f"  [FAILED    ] {rid:<28} ({rs['Url']})")
        elif not prev_sha:
            r_status = "NEW"
            radar_new += 1
            cur_disp = cur_sha
            print(f"  [NEW       ] {rid:<28} rev={cur_sha}  ({rs['Families']})")
        elif prev_sha != cur_sha:
            r_status = "UPDATED"
            radar_updated += 1
            cur_disp = cur_sha
            print(f"  [UPDATED   ] {rid:<28} {prev_sha} -> {cur_sha}  ({rs['Families']})")
        else:
            r_status = "UP-TO-DATE"
            radar_up_to_date += 1
            cur_disp = cur_sha
            print(f"  [UP-TO-DATE] {rid:<28} rev={cur_sha}")

        new_radar_lock[rid] = {
            "id": rid,
            "group": rs["Group"],
            "url": rs["Url"],
            "families": rs["Families"],
            "sha": cur_sha or prev_sha,
        }
        radar_rows.append(
            {
                "Id": rid,
                "Group": rs["Group"],
                "Url": rs["Url"],
                "Families": rs["Families"],
                "Gpu": rs["Gpu"],
                "Notes": rs["Notes"],
                "Sha": cur_disp,
                "Status": r_status,
            }
        )

    # 6. Inspect mpv.conf & installed .glsl metadata, then write lock & reference files
    mpv_conf_path = portable_dir / "mpv.conf"
    mpv_conf_txt = mpv_conf_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff") if mpv_conf_path.is_file() else ""
    has_gpu_next = bool(re.search(r"(?m)^\s*vo\s*=\s*gpu-next\b", mpv_conf_txt))
    has_vulkan = bool(re.search(r"(?m)^\s*gpu-api\s*=\s*vulkan\b", mpv_conf_txt))
    has_linear_down_no = bool(re.search(r"(?m)^\s*linear-downscaling\s*=\s*no\b", mpv_conf_txt))

    if not args.check_only:
        utc_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        lock_payload = {
            "generated_utc": utc_now,
            "mode": args.mode,
            "playkit_head": playkit_head,
            "upstream_radar": new_radar_lock,
            "items": new_lock_items,
        }
        write_utf8_no_bom_lf(lock_path, json.dumps(lock_payload, indent=2, ensure_ascii=False))

        parsed_meta = parse_glsl_metadata(shaders_dir)
        md_lines = [
            "# mpv GLSL 著色器管理清單與 GPU 分級指南",
            "",
            f"- **更新時間 (UTC):** `{utc_now}` | **模式:** `{args.mode}`",
            "- **本機狀態提醒:** 本腳本不會在 `mpv.conf` 預設掛載任何 Shader；請參考下方快捷鍵與 `mpv-shaders-presets.conf` 按需開啟。",
            "",
            "## 1. 依賴與環境檢查（偵測 `portable_config/mpv.conf`）",
            "",
            f"- `vo=gpu-next`（`ArtCNN` / `CuNNy` / 全部 `//!PARAM` 即時調參必備）: **{'OK（已設定）' if has_gpu_next else '尚未在 mpv.conf 看到，建議加上 `vo=gpu-next`'}**",
            f"- `gpu-api=vulkan`（`CuNNy-*-Q` DP4A 加速版必備）: **{'OK（已設定 Vulkan）' if has_vulkan else '目前為 auto 或未鎖定 Vulkan；若要跑 -Q DP4A 版請設 `gpu-api=vulkan`'}**",
            f"- `linear-downscaling=no`（`SSimDownscaler_RT` 官方建議搭配）: **{'OK（已設定）' if has_linear_down_no else '未設定；使用 SSimDownscaler_RT 時建議於 mpv.conf 加入 `linear-downscaling=no`'}**",
            f"- `scripts/input_plus.lua`（按住比對與步進調參輔助腳本）: **{'已就緒' if (scripts_dir / 'input_plus.lua').is_file() else '未安裝（移除 -SkipInputPlus 可自動補裝）'}**",
            "",
            "## 2. GPU 等級建議速查",
            "",
            "| 等級 | 典型硬體 | 建議組合（已寫入 `input-shaders.conf`） |",
            "|---|---|---|",
            "| **內顯 iGPU / 低功耗筆電** | AMD Radeon 780M / 680M、Intel Arc iGPU / UHD | `Ctrl+1`：`CfL_Prediction_Lite` + `CAS-scaled`（日常極省電） |",
            "| **寫實影片主力（強內顯 / 入門~中階獨顯）** | RTX 3050~4060、RX 6600~7600 | `Ctrl+2`：`FSRCNNX_x2_8-0-4-1` + `CfL_Prediction` + `SSimDownscaler_RT` + `adaptive-sharpen_RT` |",
            "| **2D 動畫專用** | 強內顯 ~ 中階獨顯 | `Ctrl+3`：`Anime4K` Mode A（Clamp + Restore_CNN_M + Upscale_CNN_x2_M + AutoDownscalePre） |",
            "| **高階神經網路** | RTX 3070 / 4070 / RX 7700 XT 以上 | `Ctrl+4`：`ArtCNN_C4F32` + `CfL_Prediction` + `SSimDownscaler_RT` |",
            "",
            "## 3. 已同步著色器明細",
            "",
            "| 檔案（`shaders/` 相對路徑） | 分類 | HOOK 階段 | 即時參數 (`//!PARAM`) | 建議 GPU 等級 | 簡短說明與依賴 | 上游版本 / 授權 |",
            "|---|---|---|---|---|---|---|",
        ]
        for row in catalog_rows:
            rel = row["RelPath"]
            meta = parsed_meta.get(rel)
            hooks_str = (meta["Hooks"] + (" *(Compute)*" if meta["Compute"] else "")) if (meta and meta["Hooks"]) else "-"
            params_str = f"`{meta['Params']}`" if (meta and meta["Params"]) else "-"
            desc_cell = f"{row['Desc']}<br/>*依賴/備註:* {row['Deps']}"
            md_lines.append(
                f"| `{rel}` | {row['Category']} | {hooks_str} | {params_str} | {row['GpuTier']} | {desc_cell} | `{row['Rev']}` ({row['License']}) |"
            )

        md_lines.extend(
            [
                "",
                "## 4. 全部原作者官方倉庫巡檢表（涵蓋 PlayKit 全 39 家族＋#596 特化專案）",
                "",
                "以下倉庫於每次執行同步或 `-CheckOnly` 時自動以 `git ls-remote` 檢查最新 commit（免消耗 GitHub API 配額）；核心超分 9 倉已整合於第 3 節，其餘家族可隨時加上 `-PlayKitFamilies <家族名稱>` 或 `-Include596` 按需安裝。",
                "",
                "| 來源分類 | 原作者倉庫 / Gist | 涵蓋 PlayKit / #596 家族 | 最新 Commit | 建議 GPU 等級 | 依賴與說明 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for rr in radar_rows:
            md_lines.append(
                f"| {rr['Group']} | [{rr['Id']}]({rr['Url']}) | {rr['Families']} | `{rr['Sha']}` ({rr['Status']}) | {rr['Gpu']} | {rr['Notes']} |"
            )

        write_utf8_no_bom_lf(portable_dir / "SHADERS_CATALOG.md", "\n".join(md_lines) + "\n")
        write_utf8_no_bom_lf(portable_dir / "mpv-shaders-presets.conf", PRESETS_CONF)
        input_conf_txt = INPUT_SHADERS_CONF_NO_INPUT_PLUS if args.skip_input_plus else INPUT_SHADERS_CONF
        write_utf8_no_bom_lf(portable_dir / "input-shaders.conf", input_conf_txt)

        if args.export_licenses_dir is not None:
            lic_dir = args.export_licenses_dir.resolve()
            lic_dir.mkdir(parents=True, exist_ok=True)
            for owner, repo_name, branch, _spdx, out_fname in SHADER_REPO_LICENSES:
                lic_url = f"https://raw.githubusercontent.com/{owner}/{repo_name}/{branch}/LICENSE"
                try:
                    lic_bytes, _ = client.fetch_bytes(lic_url, accept="text/plain")
                    lic_txt = lic_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
                    write_utf8_no_bom_lf(lic_dir / out_fname, lic_txt)
                except Exception as exc:
                    cnt_failed += 1
                    print(f"  [FAILED    ] license:{out_fname:<30} {exc}")
            for gist_id, (_spdx, out_fname) in GIST_LICENSE_FILES.items():
                hdr_txt = gist_license_headers.get(gist_id)
                if not hdr_txt:
                    cnt_failed += 1
                    print(f"  [FAILED    ] gist-license:{gist_id:<25} missing extracted copyright header")
                    continue
                write_utf8_no_bom_lf(lic_dir / out_fname, hdr_txt)
            for out_fname, hdr_txt in release_asset_headers.items():
                write_utf8_no_bom_lf(lic_dir / out_fname, hdr_txt)

            manifest_lines = [
                "# Bundled mpv GLSL Shader Licenses",
                "",
                f"- **Generated (UTC):** `{utc_now}` | **Mode:** `{args.mode}`",
                "- **GPLv3 Section 5 Aggregate Notice:** The 25 bundled GLSL shaders below are separate runtime-loaded text resources, are NOT statically linked into `mpv.exe`, and are NOT relicensed under `GPL-3.0-only`/`GPL-3.0-or-later`. Each shader retains its respective upstream license (`MIT`, `BSD-2-Clause`, or `LGPL-3.0-or-later`). Unlicensed/ambiguous third-party collections (`hooke007/mpv_PlayKit`, `scripts/input_plus.lua`) are excluded from redistributable archives.",
                "- **FSRCNNX Upstream Note:** Released shader assets (`FSRCNNX_x2_8-0-4-1.glsl`, `FSRCNNX_x2_16-0-4-1.glsl`) carry `LGPL-3.0-or-later` file headers ([`igv-FSRCNNX-shaders-LGPL-3.0-or-later.txt`](./igv-FSRCNNX-shaders-LGPL-3.0-or-later.txt)); the upstream training repository root `LICENSE` (`GPL-3.0-only`) is also archived as [`igv-FSRCNN-TensorFlow-repo-GPL-3.0-only.txt`](./igv-FSRCNN-TensorFlow-repo-GPL-3.0-only.txt).",
                "",
                "| Shader (`portable_config/shaders/...`) | Upstream / Author | Revision / Tag | SPDX License | License Text File |",
                "|---|---|---|---|---|",
            ]
            for row in catalog_rows:
                lf_name = row.get("LicenseFile") or "-"
                lf_cell = f"[{lf_name}](./{lf_name})" if lf_name != "-" else "-"
                s_url = row.get("SourceUrl") or ""
                src_cell = f"[{row['Source']}]({s_url})" if s_url else row["Source"]
                manifest_lines.append(
                    f"| `{row['RelPath']}` | {src_cell} | `{row['Rev']}` | `{row['License']}` | {lf_cell} |"
                )
            write_utf8_no_bom_lf(lic_dir / "SHADER_LICENSES_MANIFEST.md", "\n".join(manifest_lines) + "\n")
            print(f"  [LICENSES  ] Exported shader licenses & SHADER_LICENSES_MANIFEST.md to {lic_dir}")

    print("\n=== 同步檢查總覽 ===")
    print(
        f"  核心/選配檔案 : NEW={cnt_new} | UPDATED={cnt_updated} | UP-TO-DATE={cnt_up_to_date} "
        f"| FAILED={cnt_failed} | LocalRT={cnt_rt_patched} (Warn={cnt_rt_warn})"
    )
    print(
        f"  全倉庫上游雷達: NEW={radar_new} | UPDATED={radar_updated} | UP-TO-DATE={radar_up_to_date} "
        f"| FAILED={radar_failed} (涵蓋 PlayKit 39 家族與 #596)"
    )
    if not has_linear_down_no:
        print("  [TIP] 你的 mpv.conf 目前未設 linear-downscaling=no；使用 SSimDownscaler_RT 時建議加上它。")

    if cnt_failed > 0 or radar_failed > 0:
        msg = f"Completed with {cnt_failed} file download failures and {radar_failed} upstream radar failures."
        if args.soft_fail:
            print(f"  [WARN] {msg} Continuing build (--soft-fail enabled).")
            return 0
        print(f"ERROR: {msg}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Pre-sync mpv GLSL shaders (Hybrid + PlayKit ALL) with local _RT patches.")
    parser.add_argument("--mpv-dir", required=True, type=Path, help="Target staged mpv folder containing portable_config/")
    parser.add_argument("--mode", choices=["Hybrid", "Official", "PlayKit"], default="Hybrid")
    parser.add_argument("--playkit-families", nargs="*", default=[], help="PlayKit families (comma-separated or ALL)")
    parser.add_argument("--include-596", action="store_true")
    parser.add_argument("--skip-input-plus", action="store_true")
    parser.add_argument("--no-local-rt-patch", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--soft-fail", action="store_true", help="Warn instead of failing build on network/rate-limit errors")
    parser.add_argument("--export-licenses-dir", type=Path, default=None, help="Directory to export verbatim upstream shader LICENSE files & SHADER_LICENSES_MANIFEST.md")
    parser.add_argument("--github-token", default="", help="Optional GitHub PAT")
    args = parser.parse_args()
    return run_sync(args)


if __name__ == "__main__":
    raise SystemExit(main())
