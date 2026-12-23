-- Database Schema for AI Resume Analyzer
-- Enforces foreign keys and cascades deletions

PRAGMA foreign_keys = ON;

-- Table 0: users (Authentication & Role-Based Access Control)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('hr', 'candidate')),
    organization_name TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

-- Table 1: analyses
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    candidate_name TEXT,
    resume_name TEXT NOT NULL,
    job_title TEXT NOT NULL,
    match_score INTEGER NOT NULL CHECK (match_score BETWEEN 0 AND 100),
    overall_summary TEXT,
    feedback_json TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);

-- Table 2: skill_gaps
CREATE TABLE IF NOT EXISTS skill_gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    skill_name TEXT NOT NULL,
    category TEXT NOT NULL,
    priority TEXT NOT NULL CHECK (priority IN ('High', 'Medium', 'Low')),
    requirement_type TEXT DEFAULT 'Mandatory',
    status TEXT DEFAULT 'Not demonstrated',
    resume_evidence TEXT,
    recommendation TEXT
);

-- Table 3: learning_progress
CREATE TABLE IF NOT EXISTS learning_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    skill_name TEXT NOT NULL,
    learning_status TEXT NOT NULL DEFAULT 'Not Started' CHECK (
        learning_status IN ('Not Started', 'Learning', 'Practicing', 'Project Completed', 'Verified')
    ),
    project_description TEXT,
    evidence_reference TEXT,
    verification_status INTEGER DEFAULT 0 CHECK (verification_status IN (0, 1)),
    updated_at TEXT DEFAULT (datetime('now'))
);

-- Performance Indexes
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_analyses_user_id ON analyses(user_id);
CREATE INDEX IF NOT EXISTS idx_analyses_created_at ON analyses(created_at);
CREATE INDEX IF NOT EXISTS idx_skill_gaps_analysis_id ON skill_gaps(analysis_id);
CREATE INDEX IF NOT EXISTS idx_skill_gaps_skill_name ON skill_gaps(skill_name);
CREATE INDEX IF NOT EXISTS idx_skill_gaps_priority ON skill_gaps(priority);
CREATE INDEX IF NOT EXISTS idx_learning_progress_analysis_id ON learning_progress(analysis_id);
CREATE INDEX IF NOT EXISTS idx_learning_progress_skill_name ON learning_progress(skill_name);
