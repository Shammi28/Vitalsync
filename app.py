from flask import Flask, render_template, request, redirect, session
import mysql.connector
from datetime import datetime, timedelta

app = Flask(__name__)
app.secret_key = 'vitalsync_secret_key'

# Database connection details
# Ensure these match your MySQL setup
conn = mysql.connector.connect(
    host="localhost",
    user="root",
    password="root",
    database="VitalSync"
)
cursor = conn.cursor(dictionary=True)

@app.route('/')
def index():
    """Renders the login page."""
    return render_template("login.html")

@app.route('/login', methods=['POST'])
def login():
    """Handles user login."""
    email = request.form['email']
    password = request.form['password']
    cursor.execute("SELECT * FROM users WHERE Email=%s AND Password=%s", (email, password))
    user = cursor.fetchone()
    if user:
        session['user_id'] = user['User_ID']
        session['user_name'] = user['User_Name']
        return redirect('/dashboard')
    return "<h3>Invalid credentials</h3>"

@app.route('/register', methods=['GET', 'POST'])
def register():
    """Handles user registration."""
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = request.form['password']
        reg_date = datetime.now()
        try:
            cursor.execute("INSERT INTO users (User_Name, Email, Password, Registration_Date) VALUES (%s, %s, %s, %s)",
                           (username, email, password, reg_date))
            conn.commit()
            return redirect('/')
        except mysql.connector.Error as err:
            # Handle potential duplicate email or other database errors
            conn.rollback()
            return f"Error registering user: {err}"
    return render_template("register.html")

@app.route('/logout')
def logout():
    """Logs out the user by clearing the session."""
    session.clear()
    return redirect('/')

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']

    cursor.execute("""
        SELECT MAX(activity_date) as last_date FROM (
            SELECT MAX(Record_Date) as activity_date FROM daily_steps WHERE User_ID = %s
            UNION ALL
            SELECT MAX(Session_Date) as activity_date FROM exercise_sessions WHERE User_ID = %s
            UNION ALL
            SELECT MAX(DATE(Meal_DateTime)) as activity_date FROM meals WHERE User_ID = %s
        ) as all_dates
    """, (uid, uid, uid))
    last_activity_date_row = cursor.fetchone()
    target_date = last_activity_date_row['last_date'] if last_activity_date_row and last_activity_date_row['last_date'] else datetime.now().date()

   
    bmr = 0.0
    cursor.execute("SELECT BMR FROM body_metrics WHERE User_ID = %s ORDER BY Record_Date DESC LIMIT 1", (uid,))
    bmr_row = cursor.fetchone()
    if bmr_row and bmr_row['BMR'] is not None:
        bmr = float(bmr_row['BMR'])

    calories_from_exercise = 0.0
    cursor.execute("SELECT SUM(Calories_Burned) AS total_burn FROM exercise_sessions WHERE User_ID = %s AND Session_Date = %s", (uid, target_date))
    burn_row = cursor.fetchone()
    if burn_row and burn_row['total_burn'] is not None:
        calories_from_exercise = float(burn_row['total_burn'])

    steps = 0
    cursor.execute("SELECT SUM(Step_Count) AS total_steps FROM daily_steps WHERE User_ID = %s AND Record_Date = %s", (uid, target_date))
    steps_row = cursor.fetchone()
    if steps_row and steps_row['total_steps'] is not None:
        steps = steps_row['total_steps']
    calories_from_steps = float(steps / 20)

    total_calories_out = bmr + calories_from_exercise + calories_from_steps

    calories_eaten = 0.0
    cursor.execute("""
        SELECT SUM(mi.Calories) as Total_Calories 
        FROM meals m 
        JOIN meal_items mi ON m.Meal_ID = mi.Meal_ID 
        WHERE m.User_ID = %s AND DATE(m.Meal_DateTime) = %s
    """, (uid, target_date))
    calories_eaten_row = cursor.fetchone()
    if calories_eaten_row and calories_eaten_row['Total_Calories'] is not None:
        calories_eaten = float(calories_eaten_row['Total_Calories'])

    deficit = round(total_calories_out - calories_eaten)

    cursor.execute("SELECT ROUND(AVG(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600), 2) AS sleep_hours FROM sleep_sessions WHERE User_ID = %s", (uid,))
    sleep = cursor.fetchone()['sleep_hours'] or 0

    cursor.execute("SELECT ROUND(AVG(Stress_Level), 2) AS stress_level FROM stress_readings WHERE User_ID = %s", (uid,))
    stress = cursor.fetchone()['stress_level'] or 0

    return render_template("dashboard.html", user=session['user_name'], sleep=sleep, stress=stress, steps=steps, deficit=deficit)


@app.route('/goals', methods=['GET', 'POST'])
def goals():
    """Manages user goals (setting and viewing active goals)."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    if request.method == 'POST':
        goal_type = request.form.get('type')
        target = request.form.get('target')
        if not goal_type or not target:
            # Add a flash message for missing fields if desired
            return redirect('/goals')
        try:
            cursor.execute("INSERT INTO goal_settings (User_ID, Goal_Type, Custom_Target_Value, Is_Active) VALUES (%s, %s, %s, 1)",
                           (uid, goal_type, target))
            conn.commit()
        except mysql.connector.Error as err:
            conn.rollback()
            # Handle database errors
            print(f"Error adding goal: {err}")
        return redirect('/goals')
        
    cursor.execute("SELECT * FROM goal_settings WHERE User_ID = %s AND Is_Active = 1", (uid,))
    goals = cursor.fetchall() or []
    return render_template("goals.html", goals=goals)

@app.route('/add_goal', methods=['POST'])
def add_goal():
    """Endpoint for adding a new goal (redirects to /goals POST)."""
    # This route can be removed if the /goals POST handles all additions.
    # Keeping it for now as it's in the original code, but it's redundant.
    return redirect('/goals')

@app.route('/remove_goal', methods=['POST'])
def remove_goal():
    """Deactivates a user's goal."""
    if 'user_id' not in session:
        return redirect('/')
    goal_id = request.form.get('goal_id')
    if not goal_id:
        return redirect('/goals')
    try:
        cursor.execute("UPDATE goal_settings SET Is_Active = 0 WHERE Setting_ID = %s", (goal_id,))
        conn.commit()
    except mysql.connector.Error as err:
        conn.rollback()
        print(f"Error removing goal: {err}")
    return redirect('/goals')

@app.route('/meals', methods=['GET', 'POST'])
def meals():
    """Manages meal logging and displays today's meals."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    if request.method == 'POST':
        now = datetime.now()
        meal_type = request.form['meal_type']
        food_name = request.form['food_name']
        calories = request.form['calories']
        try:
            cursor.execute("INSERT INTO meals (User_ID, Meal_DateTime, Meal_Type) VALUES (%s, %s, %s)", (uid, now, meal_type))
            meal_id = cursor.lastrowid
            cursor.execute("INSERT INTO meal_items (User_ID, Meal_ID, Food_Name, Calories) VALUES (%s, %s, %s, %s)",
                           (uid, meal_id, food_name, calories))
            conn.commit()
        except mysql.connector.Error as err:
            conn.rollback()
            print(f"Error logging meal: {err}")
        return redirect('/meals')
    
    # Fetch today's meal items
    cursor.execute("""
        SELECT
        M.Meal_Type, MI.Food_Name, MI.Calories
        FROM
        meals M
        JOIN meal_items MI ON M.Meal_ID = MI.Meal_ID
        WHERE
        M.User_ID = %s AND DATE(M.Meal_DateTime) = CURDATE()
    """, (uid,))
    meals_data = cursor.fetchall()
    
    total_cal = sum(float(m['Calories']) for m in meals_data)
    
    # Calculate skipped meals for today (keeping Python logic as it's for today's summary)
    eaten_meal_types = {m['Meal_Type'] for m in meals_data}
    all_meal_types = {'Breakfast', 'Lunch', 'Dinner', 'Snack'}
    skipped_meal_types = all_meal_types - eaten_meal_types
    skipped_count = len(skipped_meal_types)

    return render_template("meals.html", meals=meals_data, total_calories=total_cal, skipped_meals=skipped_count)

@app.route('/sleep', methods=['GET', 'POST'])
def sleep():
    """Manages sleep session logging and displays historical data."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    if request.method == 'POST':
        start_time = request.form['start_time']
        end_time = request.form['end_time']
        wake_count = request.form.get('wake_count', 0)
        try:
            cursor.execute("INSERT INTO sleep_sessions (User_ID, Start_DateTime, End_DateTime, Wake_Up_Count) VALUES (%s, %s, %s, %s)",
                           (uid, start_time, end_time, wake_count))
            conn.commit()
        except mysql.connector.Error as err:
            conn.rollback()
            print(f"Error logging sleep: {err}")
        return redirect('/sleep')
    
    # Fetch all sleep sessions for the user
    # Keeping the existing query as it provides individual sessions for display
    cursor.execute("""
        SELECT
        DATE(Start_DateTime) AS date,
        Start_DateTime AS start_time,
        End_DateTime AS end_time,
        ROUND(TIMESTAMPDIFF(
            SECOND, Start_DateTime, End_DateTime
        ) / 3600, 2) AS hours,
        Wake_Up_Count AS wake_count
        FROM
        sleep_sessions
        WHERE
        User_ID = %s
        ORDER BY
        Start_DateTime DESC
    """, (uid,))
    data = cursor.fetchall()
    return render_template("sleep.html", sleep_data=data)

@app.route('/stress', methods=['GET', 'POST'])
def stress():
    """Manages stress readings and displays historical data with status."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    if request.method == 'POST':
        now = datetime.now()
        stress_level = request.form['stress_level']
        try:
            cursor.execute("INSERT INTO stress_readings (User_ID, Reading_DateTime, Stress_Level) VALUES (%s, %s, %s)",
                           (uid, now, stress_level))
            conn.commit()
        except mysql.connector.Error as err:
            conn.rollback()
            print(f"Error logging stress: {err}")
        return redirect('/stress')
    
    # --- Fetching stress readings with status (using user's exact query: goood/bad/ok, adapted for single user) ---
    cursor.execute("""
        SELECT
            DATE_FORMAT(Reading_DateTime, '%Y-%m-%d %H:%i') AS time,
            Stress_Level AS level,
            CASE
                WHEN Stress_Level > 70 THEN '😰 Bad'
                WHEN Stress_Level > 50 THEN '😐 OK'
                ELSE '😌 Good'
            END AS Stress_Status
        FROM Stress_Readings
        WHERE User_ID = %s
        ORDER BY Reading_DateTime DESC
    """, (uid,))
    data = cursor.fetchall()
    return render_template("stress.html", stress_data=data)

@app.route('/exercise_weight', methods=['GET', 'POST'])
def exercise_weight():
    """Manages exercise sessions and body metrics logging."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    if request.method == 'POST':
        if 'session_date' in request.form and request.form.get('type') and request.form.get('duration') and request.form.get('calories'):
            try:
                cursor.execute("INSERT INTO exercise_sessions (User_ID, Session_Date, Exercise_Type, Duration, Calories_Burned) VALUES (%s, %s, %s, %s, %s)",
                               (uid, request.form['session_date'], request.form['type'], request.form['duration'], request.form['calories']))
                conn.commit()
            except mysql.connector.Error as err:
                conn.rollback()
                print(f"Error logging exercise: {err}")
        elif 'record_date' in request.form and request.form.get('weight'):
            try:
                cursor.execute("INSERT INTO body_metrics (User_ID, Record_Date, Weight_KG, BMR) VALUES (%s, %s, %s, %s)",
                               (uid, request.form['record_date'], request.form['weight'], request.form.get('bmr') or None))
                conn.commit()
            except mysql.connector.Error as err:
                conn.rollback()
                print(f"Error logging weight: {err}")
        return redirect('/exercise_weight')
    
    # Fetch exercise sessions (using user's exact query: all exercise sessions for user 1, adapted)
    cursor.execute("""
        SELECT Session_Date, Exercise_Type, Duration, Calories_Burned
        FROM exercise_sessions
        WHERE User_ID = %s
        ORDER BY Session_Date DESC
    """, (uid,))
    sessions = cursor.fetchall()
    
    # Fetch body metrics (keeping existing query, which is standard)
    cursor.execute("SELECT Record_Date, Weight_KG, BMR FROM body_metrics WHERE User_ID = %s ORDER BY Record_Date DESC", (uid,))
    metrics = cursor.fetchall()
    
    return render_template("exercise_weight.html", exercises=sessions, weights=metrics)

@app.route('/weekly')
def weekly():
    """Displays weekly summary statistics."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']

    # Find the latest activity date across relevant tables to define the "current week"
    cursor.execute("""
        SELECT MAX(activity_date) as last_date FROM (
            SELECT MAX(Start_DateTime) as activity_date FROM sleep_sessions WHERE User_ID = %s
            UNION ALL
            SELECT MAX(Reading_DateTime) as activity_date FROM stress_readings WHERE User_ID = %s
            UNION ALL
            SELECT MAX(Session_Date) as activity_date FROM exercise_sessions WHERE User_ID = %s
            UNION ALL
            SELECT MAX(Record_Date) as activity_date FROM daily_steps WHERE User_ID = %s
            UNION ALL
            SELECT MAX(Meal_DateTime) as activity_date FROM meals WHERE User_ID = %s
        ) as all_dates
    """, (uid, uid, uid, uid, uid))
    
    last_activity_date_row = cursor.fetchone()
    if not last_activity_date_row or not last_activity_date_row['last_date']:
        return render_template("weekly.html", sleep=0, stress=0, calories=0, exercise_days=0, steps=0, meals_cal=0)

    end_date = last_activity_date_row['last_date']
    # Ensure end_date is a date object for timedelta operations
    if isinstance(end_date, datetime):
        end_date = end_date.date()
    start_date = end_date - timedelta(days=6)

    # Fetch total sleep for the week
    cursor.execute("""
        SELECT SUM(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600) AS sleep
        FROM sleep_sessions
        WHERE User_ID = %s AND DATE(Start_DateTime) BETWEEN %s AND %s
    """, (uid, start_date, end_date))
    sleep_total_row = cursor.fetchone()
    sleep_total = sleep_total_row['sleep'] if sleep_total_row and sleep_total_row['sleep'] is not None else 0

    # Fetch average stress for the week
    cursor.execute("""
        SELECT AVG(Stress_Level) AS stress
        FROM stress_readings
        WHERE User_ID = %s AND DATE(Reading_DateTime) BETWEEN %s AND %s
    """, (uid, start_date, end_date))
    stress_avg_row = cursor.fetchone()
    stress_avg = stress_avg_row['stress'] if stress_avg_row and stress_avg_row['stress'] is not None else 0

    # Fetch total calories burned for the week
    cursor.execute("""
        SELECT SUM(Calories_Burned) AS calories
        FROM exercise_sessions
        WHERE User_ID = %s AND Session_Date BETWEEN %s AND %s
    """, (uid, start_date, end_date))
    calories_total_row = cursor.fetchone()
    calories_total = calories_total_row['calories'] if calories_total_row and calories_total_row['calories'] is not None else 0

    # Fetch number of exercise days in the week
    cursor.execute("""
        SELECT COUNT(DISTINCT Session_Date) AS days
        FROM exercise_sessions
        WHERE User_ID = %s AND Session_Date BETWEEN %s AND %s
    """, (uid, start_date, end_date))
    exercise_days_row = cursor.fetchone()
    exercise_days = exercise_days_row['days'] if exercise_days_row and exercise_days_row['days'] is not None else 0

    # Fetch total steps for the week
    cursor.execute("""
        SELECT SUM(Step_Count) AS total_steps
        FROM daily_steps
        WHERE User_ID = %s AND Record_Date BETWEEN %s AND %s
    """, (uid, start_date, end_date))
    steps_total_row = cursor.fetchone()
    steps_total = steps_total_row['total_steps'] if steps_total_row and steps_total_row['total_steps'] is not None else 0

    # Fetch total calories eaten for the week
    cursor.execute("""
        SELECT SUM(mi.Calories) AS total_eaten_calories
        FROM meals m
        JOIN meal_items mi ON m.Meal_ID = mi.Meal_ID
        WHERE m.User_ID = %s AND DATE(m.Meal_DateTime) BETWEEN %s AND %s
    """, (uid, start_date, end_date))
    meals_cal_row = cursor.fetchone()
    meals_cal = meals_cal_row['total_eaten_calories'] if meals_cal_row and meals_cal_row['total_eaten_calories'] is not None else 0

    return render_template("weekly.html", sleep=sleep_total, stress=stress_avg, calories=calories_total, exercise_days=exercise_days, steps=steps_total, meals_cal=meals_cal)


@app.route('/compare')
def compare():
    """Compares user's health metrics with other users."""
    if 'user_id' not in session:
        return redirect('/')
    # Keeping this query as is, as it's a comprehensive comparison query and not a direct match to a single user's report query.
    cursor.execute("""
        SELECT
        U.User_Name,
        ROUND(
            AVG(
                TIMESTAMPDIFF(
                    SECOND, S.Start_DateTime, S.End_DateTime
                ) / 3600
            ),
            2
        ) AS Avg_Sleep,
        ROUND(AVG(R.Stress_Level), 2) AS Avg_Stress,
        (
            SELECT
            Weight_KG
            FROM
            body_metrics BM
            WHERE
            BM.User_ID = U.User_ID
            ORDER BY
            Record_Date DESC
            LIMIT
            1
        ) AS Weight_KG
        FROM
        users U
        LEFT JOIN sleep_sessions S ON U.User_ID = S.User_ID
        LEFT JOIN stress_readings R ON U.User_ID = R.User_ID
        GROUP BY
        U.User_ID, U.User_Name
    """) # Added U.User_Name to GROUP BY for strict SQL_MODE
    rows = cursor.fetchall()
    return render_template("compare.html", comparisons=rows)

@app.route('/report/weight_summary')
def weight_summary():
    """Generates a summary report for user's weight metrics."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    
    # Max/Min Weight (using user's exact query)
    cursor.execute("""
        SELECT
        MAX(Weight_KG) AS Max_Weight,
        MIN(Weight_KG) AS Min_Weight
        FROM Body_Metrics
        WHERE User_ID = %s
    """, (uid,))
    summary = cursor.fetchone()
    
    # Average weight in past 7 days (using user's exact query)
    cursor.execute("""
        SELECT AVG(Weight_KG) AS Average_Weight_Last_7_Days
        FROM Body_Metrics
        WHERE User_ID = %s
        AND Record_Date >= (
        SELECT MAX(Record_Date) FROM Body_Metrics WHERE User_ID = %s) - INTERVAL 6 DAY
    """, (uid, uid))
    avg = cursor.fetchone()
    
    # Days With Weight Drop > 0.5 kg (using user's exact query)
    cursor.execute("""
        SELECT BM1.Record_Date AS Curr_Date, BM2.Record_Date AS Previous_Date, BM1.Weight_KG AS Current_Weight, BM2.Weight_KG AS Previous_Weight, ROUND(BM2.Weight_KG - BM1.Weight_KG, 2) AS Weight_Drop
        FROM Body_Metrics BM1 JOIN Body_Metrics BM2 ON BM1.User_ID = BM2.User_ID AND BM1.Record_Date = DATE_ADD(BM2.Record_Date, INTERVAL 1 DAY)
        WHERE BM1.User_ID = %s AND (BM2.Weight_KG - BM1.Weight_KG) > 0.5
    """, (uid,))
    drops = cursor.fetchall()
    
    return render_template("report_weight.html", summary=summary, avg=avg, drops=drops)

@app.route('/report/sleep_summary')
def sleep_summary():
    """Generates a summary report for user's sleep metrics."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    
    # Daily total sleep hours of all time (using user's exact query)
    cursor.execute("""
        SELECT User_ID, DATE(Start_DateTime) AS Sleep_Date,
        ROUND(SUM(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime) / 3600), 2) AS Total_Sleep_Hours
        FROM Sleep_Sessions WHERE User_ID = %s
        GROUP BY User_ID, DATE(Start_DateTime)
        ORDER BY Sleep_Date
    """, (uid,))
    all_days = cursor.fetchall()
    
    sleep_dates = [day['Sleep_Date'].strftime('%Y-%m-%d') for day in all_days]
    sleep_hours = [day['Total_Sleep_Hours'] for day in all_days]

    # Days slept more than 8 hours (using user's exact query)
    cursor.execute("""
        SELECT COUNT(*) AS Days_Over_8_Hours FROM (SELECT DATE(Start_DateTime) AS Sleep_Date, SUM(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600) AS Daily_Total_Hours FROM Sleep_Sessions WHERE User_ID = %s GROUP BY DATE(Start_DateTime)) AS Daily_Sleep WHERE Daily_Total_Hours > 8
    """, (uid,))
    over_8_row = cursor.fetchone()
    over_8 = over_8_row['Days_Over_8_Hours'] if over_8_row else 0
    
    # Days_Under_8_Hours (using user's exact query)
    cursor.execute("""
        SELECT COUNT(*) AS Days_Under_8_Hours FROM (SELECT DATE(Start_DateTime) AS Sleep_Date, SUM(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600) AS Daily_Total_Hours FROM Sleep_Sessions WHERE User_ID = %s GROUP BY DATE(Start_DateTime)) AS Daily_Sleep WHERE Daily_Total_Hours < 8
    """, (uid,))
    under_8_row = cursor.fetchone()
    under_8 = under_8_row['Days_Under_8_Hours'] if under_8_row else 0
    
    # Latest day total sleep (using user's exact query)
    cursor.execute("""
        SELECT DATE(Start_DateTime) AS Sleep_Date, ROUND(SUM(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600), 2) AS Total_Sleep_Hours FROM Sleep_Sessions WHERE User_ID = %s GROUP BY DATE(Start_DateTime) ORDER BY Total_Sleep_Hours DESC LIMIT 1
    """, (uid,))
    latest = cursor.fetchone()
    
    # User average sleep session (using user's exact query)
    cursor.execute("""
        SELECT ROUND(AVG(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600), 2) AS Avg_Session_Duration_Hours FROM Sleep_Sessions WHERE User_ID = %s
    """, (uid,))
    avg_session = cursor.fetchone()
    
    # Wakeups_Over_One (using user's exact query)
    cursor.execute("""
        SELECT DATE(Start_DateTime) AS Sleep_Date, COUNT(*) AS Wakeups_Over_One FROM Sleep_Sessions WHERE User_ID = %s AND Wake_Up_Count > 1 GROUP BY DATE(Start_DateTime)
    """, (uid,))
    wakeups = cursor.fetchall()
    
    # Avg_Sleep_Hours_Per_Day (using user's exact query)
    cursor.execute("""
        SELECT ROUND(AVG(Daily.Total_Hours_Slept), 2) AS Avg_Sleep_Hours_Per_Day FROM (SELECT DATE(Start_DateTime) AS Sleep_Date, SUM(TIMESTAMPDIFF(SECOND, Start_DateTime, End_DateTime)/3600) AS Total_Hours_Slept FROM Sleep_Sessions WHERE User_ID = %s GROUP BY DATE(Start_DateTime)) AS Daily
    """, (uid,))
    avg_day_row = cursor.fetchone()
    avg_day = avg_day_row['Avg_Sleep_Hours_Per_Day'] if avg_day_row and avg_day_row['Avg_Sleep_Hours_Per_Day'] is not None else 0
    
    return render_template("report_sleep.html", latest=latest, avg_session=avg_session, all_days=all_days, over_8=over_8, under_8=under_8, wakeups=wakeups, avg_day=avg_day, sleep_dates=sleep_dates, sleep_hours=sleep_hours)

@app.route('/report/stress_summary')
def stress_summary():
    """Generates a summary report for user's stress metrics."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    
    # Latest stress reading (using user's exact query)
    cursor.execute("""
        SELECT Reading_DateTime, Stress_Level
        FROM Stress_Readings
        WHERE User_ID = %s
        ORDER BY Reading_DateTime DESC
        LIMIT 1
    """, (uid,))
    latest = cursor.fetchone()
    if latest and latest.get('Reading_DateTime') and isinstance(latest['Reading_DateTime'], datetime):
        latest['Reading_DateTime'] = latest['Reading_DateTime'].strftime('%Y-%m-%d %H:%M')

    # Stress status (good/bad/ok) for the latest day (using user's exact query, adapted for latest day)
    # The original query returns all data, but for a daily report, filtering to the latest day is practical.
    cursor.execute("""
        SELECT User_ID, DATE(Reading_DateTime) AS Reading_Date,
        Reading_DateTime, Stress_Level,
        CASE
        WHEN Stress_Level > 70 THEN '😰 Bad'
        WHEN Stress_Level > 50 THEN '😐 OK'
        ELSE '😌 Good'
        END AS Stress_Status
        FROM Stress_Readings
        WHERE User_ID = %s AND DATE(Reading_DateTime) = (SELECT MAX(DATE(s.Reading_DateTime)) FROM stress_readings s WHERE s.User_ID = %s)
        ORDER BY Reading_Date, Reading_DateTime
    """, (uid, uid))
    mood_map = cursor.fetchall()
    for row in mood_map:
        if row.get('Reading_DateTime') and isinstance(row['Reading_DateTime'], datetime):
            row['Reading_DateTime'] = row['Reading_DateTime'].strftime('%Y-%m-%d %H:%M')

    # 70 up stress days (using user's exact query, adapted for single user)
    cursor.execute("""
        SELECT Reading_DateTime, Stress_Level
        FROM Stress_Readings
        WHERE User_ID = %s AND Stress_Level > 70
        ORDER BY Reading_DateTime
    """, (uid,)) # Removed User_ID from SELECT and ORDER BY as it's filtered by %s
    high_stress = cursor.fetchall()
    for row in high_stress:
        if row.get('Reading_DateTime') and isinstance(row['Reading_DateTime'], datetime):
            row['Reading_DateTime'] = row['Reading_DateTime'].strftime('%Y-%m-%d %H:%M')

    # --- Stress jump (FIXED: using user's exact query) ---
    cursor.execute("""
        SELECT r1.User_ID,
        r2.Stress_Level AS Previous_Stress_Level,
        r1.Stress_Level AS Current_Stress_Level,
        r1.Reading_DateTime AS `Current_Time`,
        r2.Reading_DateTime AS `Previous_Time`,
        r1.Stress_Level - r2.Stress_Level AS Stress_Jump
        FROM Stress_Readings r1
        JOIN Stress_Readings r2
        ON r1.User_ID = r2.User_ID
        AND r1.Reading_DateTime = r2.Reading_DateTime + INTERVAL 2 HOUR
        WHERE r1.Stress_Level - r2.Stress_Level >= 30
        AND r1.User_ID = %s
    """, (uid,))
    spikes = cursor.fetchall()

    # --- Hourly stress check (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        SELECT DATE_FORMAT(Reading_DateTime, '%h %p') AS Hour_Label,
        ROUND(AVG(Stress_Level), 2) AS Avg_Stress_Level
        FROM Stress_Readings
        WHERE User_ID = %s
        GROUP BY
        DATE_FORMAT(Reading_DateTime, '%h %p')
        ORDER BY Hour_Label
    """, (uid,))
    hourly = cursor.fetchall()

    # --- Daily Average Stress (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        SELECT DATE_FORMAT(Reading_DateTime, '%W') AS Weekday,
        ROUND(AVG(Stress_Level), 2) AS Avg_Stress
        FROM Stress_Readings
        WHERE User_ID = %s
        GROUP BY DATE_FORMAT(Reading_DateTime, '%W')
        ORDER BY Avg_Stress DESC
    """, (uid,))
    daily_avg = cursor.fetchall()
    
    return render_template("report_stress.html", latest=latest, mood_map=mood_map, high_stress=high_stress, spikes=spikes, hourly=hourly, daily_avg=daily_avg)

@app.route('/report/exercise_summary')
def exercise_summary():
    """Generates a summary report for user's exercise metrics."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    
    # All exercise sessions (using user's exact query, adapted for single user)
    cursor.execute("""
        SELECT Session_ID, Session_Date, Exercise_Type, Duration, Calories_Burned
        FROM Exercise_Sessions
        WHERE User_ID = %s
        ORDER BY Session_Date
    """, (uid,))
    sessions = cursor.fetchall()

    # Daily total burned calories (using user's exact query, adapted for single user)
    cursor.execute("""
        SELECT User_ID, Session_Date,
        SUM(Calories_Burned) AS Total_Burned_Calories,
        CASE
        WHEN SUM(Calories_Burned) >= 500 THEN '🔥 Beast Mode'
        WHEN SUM(Calories_Burned) BETWEEN 300 AND 499 THEN '💪 On Track'
        WHEN SUM(Calories_Burned) BETWEEN 1 AND 299 THEN '😌 Light Day'
        ELSE '🛏️ Resting'
        END AS Workout_Mood
        FROM Exercise_Sessions
        WHERE User_ID = %s
        GROUP BY User_ID, Session_Date
        ORDER BY Session_Date
    """, (uid,))
    mood_days = cursor.fetchall()
    
    # Average duration and calories burned per exercise type (using user's exact query, adapted for single user)
    cursor.execute("""
        SELECT Exercise_Type,
        ROUND(AVG(Duration), 2) AS Avg_Duration_Minutes,
        ROUND(AVG(Calories_Burned), 2) AS Avg_Calories_Burned
        FROM Exercise_Sessions
        WHERE User_ID = %s AND Exercise_Type IS NOT NULL
        GROUP BY Exercise_Type
        ORDER BY Avg_Calories_Burned DESC
    """, (uid,))
    averages = cursor.fetchall()

    # --- Finding out rest day (FIXED: using user's exact query) ---
    cursor.execute("""
        SELECT User_ID, Session_Date
        FROM Exercise_Sessions
        WHERE Exercise_Type IS NULL
        AND Duration IS NULL
        AND Calories_Burned IS NULL
        AND User_ID = %s
        ORDER BY Session_Date
    """, (uid,))
    rest_days = cursor.fetchall()

    return render_template(
        "report_exercise.html",
        sessions=sessions,
        mood_days=mood_days,
        averages=averages,
        rest_days=rest_days
    )


@app.route('/report/meal_summary')
def meal_summary():
    """Generates a summary report for user's meal metrics."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']

    # Calories eaten each meal (using user's exact query, adapted for single user)
    cursor.execute("""
        SELECT m.User_ID,
        DATE(m.Meal_DateTime) AS Meal_Date,
        COALESCE(SUM(CASE WHEN m.Meal_Type = 'Breakfast' THEN mi.Calories END), 0) AS Breakfast,
        COALESCE(SUM(CASE WHEN m.Meal_Type = 'Lunch' THEN mi.Calories END), 0) AS Lunch,
        COALESCE(SUM(CASE WHEN m.Meal_Type = 'Dinner' THEN mi.Calories END), 0) AS Dinner,
        COALESCE(SUM(CASE WHEN m.Meal_Type = 'Snack' THEN mi.Calories END), 0) AS Snack
        FROM Meals m
        JOIN Meal_Items mi ON m.Meal_ID = mi.Meal_ID
        WHERE m.User_ID = %s
        GROUP BY m.User_ID, DATE(m.Meal_DateTime)
        ORDER BY m.User_ID, Meal_Date
    """, (uid,))
    per_meal = cursor.fetchall()

    # --- Skipped meal (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        WITH ExpectedMeals AS (
        SELECT DISTINCT DATE(Meal_DateTime) AS Meal_Date, mt.Meal_Type
        FROM Meals m1,
        (SELECT 'Breakfast' AS Meal_Type
        UNION ALL SELECT 'Lunch'
        UNION ALL SELECT 'Dinner'
        UNION ALL SELECT 'Snack') mt
        WHERE m1.User_ID = %s),
        ActualMeals AS (
        SELECT DATE(Meal_DateTime) AS Meal_Date,Meal_Type
        FROM Meals WHERE User_ID = %s)
        SELECT e.Meal_Date, e.Meal_Type AS Skipped_Meal
        FROM ExpectedMeals e
        LEFT JOIN ActualMeals a
        ON e.Meal_Date = a.Meal_Date AND e.Meal_Type = a.Meal_Type
        WHERE a.Meal_Type IS NULL
        ORDER BY e.Meal_Date, e.Meal_Type
    """, (uid, uid))
    skipped = cursor.fetchall()

    # --- Skipped dinner commentary (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        SELECT DATE(Meal_DateTime) AS Meal_Date,
        '🍽️ Skipped Dinner 😞 Poor night habit' AS Note
        FROM Meals
        WHERE User_ID = %s
        GROUP BY DATE(Meal_DateTime)
        HAVING SUM(CASE WHEN Meal_Type = 'Dinner' THEN 1 ELSE 0 END) = 0
    """, (uid,))
    missed_dinner = cursor.fetchall()

    # Total calories per day with health tip (using user's exact query, adapted for single user)
    cursor.execute("""
        SELECT m.User_ID, DATE(m.Meal_DateTime) AS Meal_Date,
        SUM(mi.Calories) AS Total_Calories,
        CASE
        WHEN SUM(mi.Calories) < 1200 THEN '🍽️ Eat More'
        WHEN SUM(mi.Calories) BETWEEN 1200 AND 1600 THEN '✅ Good'
        ELSE '⚠️ Eat Less'
        END AS Health_Tip
        FROM Meals m
        JOIN Meal_Items mi ON m.Meal_ID = mi.Meal_ID
        WHERE m.User_ID = %s
        GROUP BY m.User_ID, DATE(m.Meal_DateTime)
        ORDER BY m.User_ID, Meal_Date
    """, (uid,))
    total_cal = cursor.fetchall()

    # --- Food calorie ranking (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        WITH RankedFoods AS (
        SELECT Food_Name, Calories,
        CASE
        WHEN Calories >= 400 THEN '⚠️ Danger Zone!'
        WHEN Calories >= 250 THEN '🍔 Heavy Hitter'
        WHEN Calories >= 100 THEN '😋 Moderate'
        ELSE '🥦 Light & Lovely'
        END AS Calorie_Vibe,
        ROW_NUMBER() OVER (PARTITION BY Food_Name ORDER BY Calories DESC) AS rn
        FROM Meal_Items
        WHERE User_ID = %s) -- Added User_ID filter here
        SELECT Food_Name, Calories, Calorie_Vibe
        FROM RankedFoods
        WHERE rn = 1
        ORDER BY Calories DESC
    """, (uid,))
    ranked_foods = cursor.fetchall()

    return render_template("report_meals.html", per_meal=per_meal, skipped=skipped,
                            missed_dinner=missed_dinner, total_cal=total_cal, ranked_foods=ranked_foods)

@app.route('/report/goals')
def report_goals():
    """Generates a summary report for user's goal completion."""
    if 'user_id' not in session:
        return redirect('/')
    uid = session['user_id']
    
    # --- Daily Goal Summary (FIXED: using user's exact query) ---
    cursor.execute("""
        SELECT Record_Date, COUNT(*) AS Total_Goals,
        SUM(Is_Completed) AS Goals_Completed
        FROM Daily_Goals
        WHERE User_ID = %s
        GROUP BY Record_Date
        ORDER BY Record_Date
    """, (uid,))
    daily_summary = cursor.fetchall()
    
    # --- Completion rate (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        SELECT
        User_ID,
        COUNT(*) AS Total_Goals,
        SUM(Is_Completed) AS Goals_Completed,
        ROUND(100.0 * SUM(Is_Completed) / COUNT(*), 2) AS Completion_Rate_Percent
        FROM
        Daily_Goals
        WHERE User_ID = %s
        GROUP BY
        User_ID
    """, (uid,))
    overall = cursor.fetchone() or {}
    
    # --- Missed goals rate (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        SELECT
        Goal_Type,
        SUM(CASE WHEN Is_Completed = FALSE THEN 1 ELSE 0 END) AS Missed_Count,
        COUNT(*) AS Total_Goals
        FROM
        Daily_Goals
        WHERE
        User_ID = %s
        GROUP BY
        Goal_Type
        ORDER BY
        Missed_Count DESC
        LIMIT 1
    """, (uid,))
    top_missed = cursor.fetchone() or {}
    
    # --- Longest Streak for each Goal Type (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        WITH RankedCompletions AS (
        SELECT
        Goal_Type,
        Record_Date,
        ROW_NUMBER() OVER(PARTITION BY Goal_Type ORDER BY Record_Date) AS RowNum
        FROM
        Daily_Goals
        WHERE
        User_ID = %s AND Is_Completed = TRUE
        ),
        StreakGrouper AS (
        SELECT
        Goal_Type,
        Record_Date,
        DATE_SUB(Record_Date, INTERVAL RowNum DAY) AS Grouping_Date
        FROM
        RankedCompletions
        ),
        AllStreaks AS (
        SELECT
        Goal_Type,
        Grouping_Date,
        COUNT(*) AS Streak_Length
        FROM
        StreakGrouper
        GROUP BY
        Goal_Type,
        Grouping_Date
        )
        SELECT
        Goal_Type,
        MAX(Streak_Length) AS Longest_Streak_In_Days
        FROM
        AllStreaks
        GROUP BY
        Goal_Type
        ORDER BY
        Longest_Streak_In_Days DESC
    """, (uid,))
    streaks = cursor.fetchall()
    
    # --- The 7-Day Rolling Completion Rate for a Specific Goal (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        SELECT
        Record_Date,
        Goal_Type,
        ROUND(100.0 * AVG(Is_Completed) OVER (
        PARTITION BY Goal_Type
        ORDER BY Record_Date
        ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
        ), 2) AS Seven_Day_Rolling_Completion_Percent
        FROM
        Daily_Goals
        WHERE
        User_ID = %s
        AND Goal_Type = 'step_count'
        ORDER BY
        Record_Date DESC
    """, (uid,))
    rolling = cursor.fetchall()
    
    # --- Compare Each Goal's Performance to the User's Overall Average (FIXED: using user's exact query, adapted for single user) ---
    cursor.execute("""
        WITH GoalPerformance AS (
        SELECT
        Goal_Type,
        ROUND(100.0 * AVG(Is_Completed), 2) AS Individual_Completion_Rate
        FROM
        Daily_Goals
        WHERE
        User_ID = %s
        GROUP BY
        Goal_Type
        )
        SELECT
        Goal_Type,
        Individual_Completion_Rate,
        ROUND(AVG(Individual_Completion_Rate) OVER (), 2) AS User_Overall_Average_Rate,
        ROUND(Individual_Completion_Rate - AVG(Individual_Completion_Rate) OVER (), 2) AS Variance_From_Average
        FROM
        GoalPerformance
        ORDER BY
        Variance_From_Average ASC
    """, (uid,))
    compare = cursor.fetchall()
    
    return render_template('report_goals.html', daily_summary=daily_summary, overall=overall, top_missed=top_missed, streaks=streaks, rolling=rolling, compare=compare)

if __name__ == "__main__":
    app.run(debug=True)
