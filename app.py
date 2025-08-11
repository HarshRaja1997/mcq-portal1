from flask import Flask, request, jsonify, render_template, redirect, url_for
from flask_cors import CORS
import sqlite3
import json
import pandas as pd
from datetime import datetime
import os

app = Flask(__name__)
CORS(app)
app.secret_key = 'your-secret-key-here'

# Initialize database
from database import init_db

init_db()


def get_db_connection():
    conn = sqlite3.connect('mcq_portal.db')
    conn.row_factory = sqlite3.Row
    return conn


# Routes
@app.route('/')
def index():
    return render_template('index.html')


@app.route('/admin')
def admin_panel():
    return render_template('admin.html')


@app.route('/student')
def student_panel():
    return render_template('student.html')


# API Endpoints
@app.route('/api/admin/login', methods=['POST'])
def admin_login():
    data = request.json
    username = data.get('username')
    password = data.get('password')

    conn = get_db_connection()
    admin = conn.execute(
        'SELECT * FROM admin_users WHERE username = ? AND password = ?',
        (username, password)
    ).fetchone()
    conn.close()

    if admin:
        return jsonify({'success': True, 'message': 'Login successful'})
    else:
        return jsonify({'success': False, 'message': 'Invalid credentials'})


@app.route('/api/student/login', methods=['POST'])
def student_login():
    data = request.json
    enrollment = data.get('enrollment').upper()

    conn = get_db_connection()
    student = conn.execute(
        'SELECT * FROM students WHERE enrollment_number = ?',
        (enrollment,)
    ).fetchone()

    # Check if already submitted
    if student:
        result = conn.execute(
            'SELECT * FROM exam_results WHERE student_id = ?',
            (student['id'],)
        ).fetchone()

        if result:
            conn.close()
            return jsonify({'success': False, 'message': 'Already submitted'})

    conn.close()

    if student:
        return jsonify({
            'success': True,
            'student': {
                'id': student['id'],
                'name': student['name'],
                'enrollment': student['enrollment_number']
            }
        })
    else:
        return jsonify({'success': False, 'message': 'Invalid enrollment'})


@app.route('/api/questions', methods=['GET'])
def get_questions():
    conn = get_db_connection()
    questions = conn.execute('SELECT * FROM questions ORDER BY id').fetchall()
    conn.close()

    return jsonify([{
        'id': q['id'],
        'question': q['question_text'],
        'options': [q['option_a'], q['option_b'], q['option_c'], q['option_d']]
    } for q in questions])


@app.route('/api/admin/upload-questions', methods=['POST'])
def upload_questions():
    try:
        if 'file' in request.files:
            # Handle file upload
            file = request.files['file']
            if file.filename.endswith(('.xlsx', '.csv')):
                df = pd.read_excel(file) if file.filename.endswith('.xlsx') else pd.read_csv(file)
                questions_data = df.to_dict('records')
            else:
                return jsonify({'success': False, 'message': 'Invalid file format'})
        else:
            # Handle text input
            questions_text = request.json.get('questions')
            questions_data = parse_questions_text(questions_text)

        conn = get_db_connection()
        # Clear existing questions
        conn.execute('DELETE FROM questions')

        # Insert new questions
        for q in questions_data:
            conn.execute('''
                INSERT INTO questions (question_text, option_a, option_b, option_c, option_d, correct_answer)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (q['question'], q['option_a'], q['option_b'], q['option_c'], q['option_d'], q['correct_answer']))

        conn.commit()
        conn.close()

        return jsonify({'success': True, 'message': f'Uploaded {len(questions_data)} questions'})

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


def parse_questions_text(text):
    # Parse the text format questions
    lines = text.strip().split('\n')
    questions = []
    current_q = {}

    for line in lines:
        line = line.strip()
        if line.startswith('Q'):
            if current_q:
                questions.append(current_q)
            current_q = {'question': line.split('.', 1)[1].strip(), 'options': []}
        elif line.startswith(('A)', 'B)', 'C)', 'D)')):
            current_q['options'].append(line[2:].strip())

    if current_q:
        questions.append(current_q)

    # Convert to database format
    formatted_questions = []
    for q in questions:
        formatted_questions.append({
            'question': q['question'],
            'option_a': q['options'][0] if len(q['options']) > 0 else '',
            'option_b': q['options'][1] if len(q['options']) > 1 else '',
            'option_c': q['options'][2] if len(q['options']) > 2 else '',
            'option_d': q['options'][3] if len(q['options']) > 3 else '',
            'correct_answer': 'A'  # Default, will be updated with answer key
        })

    return formatted_questions


@app.route('/api/admin/upload-answers', methods=['POST'])
def upload_answer_key():
    try:
        answers = request.json.get('answers')
        answer_lines = answers.strip().split('\n')

        conn = get_db_connection()

        for line in answer_lines:
            if '.' in line:
                parts = line.split('.')
                q_num = int(parts[0].strip())
                answer = parts[1].strip().upper()

                conn.execute('''
                    UPDATE questions SET correct_answer = ? WHERE id = ?
                ''', (answer, q_num))

        conn.commit()
        conn.close()

        return jsonify({'success': True, 'message': 'Answer key updated'})

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@app.route('/api/submit-exam', methods=['POST'])
def submit_exam():
    try:
        data = request.json
        student_id = data.get('student_id')
        answers = data.get('answers')

        # Calculate score
        conn = get_db_connection()
        questions = conn.execute('SELECT * FROM questions ORDER BY id').fetchall()

        score = 0
        for q in questions:
            if str(q['id']) in answers and answers[str(q['id'])] == q['correct_answer']:
                score += 1

        # Save result
        conn.execute('''
            INSERT INTO exam_results (student_id, score, total_questions, answers)
            VALUES (?, ?, ?, ?)
        ''', (student_id, score, len(questions), json.dumps(answers)))

        conn.commit()
        conn.close()

        return jsonify({
            'success': True,
            'score': score,
            'total': len(questions),
            'percentage': round((score / len(questions)) * 100, 2)
        })

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@app.route('/api/admin/results', methods=['GET'])
def get_results():
    conn = get_db_connection()
    results = conn.execute('''
        SELECT er.*, s.name, s.enrollment_number
        FROM exam_results er
        JOIN students s ON er.student_id = s.id
        ORDER BY er.submission_time DESC
    ''').fetchall()
    conn.close()

    return jsonify([{
        'enrollment': r['enrollment_number'],
        'name': r['name'],
        'score': r['score'],
        'total': r['total_questions'],
        'percentage': round((r['score'] / r['total_questions']) * 100, 2),
        'submission_time': r['submission_time']
    } for r in results])


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)