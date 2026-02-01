# 🗣️ Text to SQL Chatbot

Welcome to the **Text to SQL Chatbot** project! Developed by **Rohith Mallela**, this project aims to bridge the gap between non-technical team members and database interactions, allowing users to query databases using natural language instead of SQL.

## 📚 Table of Contents
- [📖 Project Overview](#project-overview)
- [🔧 Features](#features)
- [🛠️ Installation](#installation)
- [🚀 Usage](#usage)
- [🗼 Architecture](#architecture)
- [📊 Evaluation](#evaluation)
- [📝 Future Work](#future-work)
- [📄 License](#license)

## 📖 Project Overview
In many companies, team members may need access to data stored in SQL databases but lack the technical skills to write SQL queries. This chatbot allows users to ask questions in natural language, converts those questions into SQL queries, and retrieves results from the database.

This project is applicable in various domains, including healthcare, retail, and finance.

## 🔧 Features
- **Natural Language Processing**: Converts user queries into SQL statements using Gemini 2.0 Flash.
- **Agentic Workflow**: Implementation of ReAct agents for robust database exploration.
- **Evaluation**: RAGAS integration to measure context precision and faithfulness.
- **Database Interaction**: Connects to MySQL databases to fetch results.

## 🛠️ Installation
To get started with the Text to SQL Chatbot, follow these steps:

1. **Clone the Repository**:
   ```bash
   git clone [https://github.com/rohithmallela/Text-to-SQL-Chatbot.git](https://github.com/rohithmallela/Text-to-SQL-Chatbot.git)
   cd Text-to-SQL-Chatbot

```

2. **Set Up MySQL**:
* Create a MySQL database and tables (e.g., `regional_sales_data`).
* Load your data from Excel sheets into the MySQL database.


3. **Configure API Keys**:
Ensure you have the necessary API keys for Google Gemini and/or Groq.

## 🗼 Architecture

The architecture consists of the following components:

* **Data Source**: Excel sheets and MySQL.
* **LLM Chain**: LangChain-powered chain using `gemini-2.0-flash`.
* **Evaluation**: RAGAS framework for scoring response helpfulness and precision.

## 📊 Evaluation

The chatbot's performance is monitored via:

* **RAGAS Metrics**: Context Precision and Faithfulness.
* **Helpfulness Rubrics**: Custom scoring based on user satisfaction.

## 📄 License

This project is licensed under the MIT License.
