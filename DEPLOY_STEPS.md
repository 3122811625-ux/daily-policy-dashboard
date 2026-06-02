# Streamlit Cloud 部署步骤

这个项目不需要 VSCode 才能运行。VSCode 只是改代码用的。

部署成别人能打开的网站，需要两个账号：

1. GitHub：用来保存 `app.py` 和 `requirements.txt`
2. Streamlit Community Cloud：用来把 GitHub 里的代码变成网站

## 第一步：在 GitHub 建仓库

1. 打开 https://github.com/new
2. Repository name 填：`daily-policy-dashboard`
3. 选择 Public
4. 不要勾选 Add a README file
5. 点击 Create repository

## 第二步：上传文件

进入新仓库后：

1. 点击 `uploading an existing file`
2. 上传这三个文件：
   - `app.py`
   - `requirements.txt`
   - `.gitignore`
3. Commit changes 点击提交

不要上传这些文件：

- `__pycache__`
- `streamlit.log`
- `streamlit.err.log`
- `crawler_state.json`
- `policy_reports`

## 第三步：在 Streamlit Cloud 部署

1. 打开 https://share.streamlit.io
2. 用 GitHub 登录
3. 点击 Create app
4. 选择 Yup, I have an app
5. Repository 选择刚才的仓库：`daily-policy-dashboard`
6. Branch 选择 `main`
7. Main file path 填：`app.py`
8. 点击 Deploy

部署完成后，Streamlit 会给你一个类似下面的网址：

```text
https://你的名字-daily-policy-dashboard-app-xxxx.streamlit.app
```

这个网址就可以发给别人。

## 重要说明

- 这个网站不会调用任何图片生成模型
- `AI摘要` 是本地规则生成的文字总结，不需要 API Key
- 如果某个官网拒绝自动抓取，页面会显示失败原因，不会影响其它来源
