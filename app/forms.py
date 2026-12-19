from flask_wtf import FlaskForm
from wtforms import (
    DateField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional

from app.models import TOPIC_LEVELS


class RegisterForm(FlaskForm):
    name = StringField("Full name", validators=[DataRequired(), Length(min=2, max=80)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120)])
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")],
    )
    confirm_password = PasswordField(
        "Confirm password",
        validators=[DataRequired(), EqualTo("password", message="Passwords do not match.")],
    )
    submit = SubmitField("Create account")


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired(), Email()])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Log in")


class SkillForm(FlaskForm):
    name = StringField("Skill name", validators=[DataRequired(), Length(max=100)])
    category = StringField("Category", validators=[Optional(), Length(max=60)])
    status = SelectField(
        "Status",
        choices=[
            ("Not Started", "Not Started"),
            ("Learning", "Learning"),
            ("Practicing", "Practicing"),
            ("On Hold", "On Hold"),
            ("Completed", "Completed"),
        ],
        validators=[DataRequired()],
    )
    description = TextAreaField("Description", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Save skill")


class TopicForm(FlaskForm):
    name = StringField("Topic name", validators=[DataRequired(), Length(max=120)])
    level = SelectField("Path stage", choices=list(TOPIC_LEVELS), default="Beginner")
    order_index = IntegerField("Sequence order", default=0, validators=[Optional(), NumberRange(min=0, max=999)])
    status = SelectField(
        "Status",
        choices=[
            ("Not Started", "Not Started"),
            ("Learning", "Learning"),
            ("Practicing", "Practicing"),
            ("Completed", "Completed"),
        ],
        validators=[DataRequired()],
    )
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Save topic")


class TaskForm(FlaskForm):
    title = StringField("Task title", validators=[DataRequired(), Length(max=160)])
    topic_id = SelectField("Topic (optional)", coerce=int, choices=[], validators=[Optional()])
    due_date = DateField("Due date (optional)", format="%Y-%m-%d", validators=[Optional()])
    priority = SelectField(
        "Priority",
        choices=[
            ("Critical", "Critical"),
            ("High", "High"),
            ("Medium", "Medium"),
            ("Low", "Low"),
        ],
        validators=[DataRequired()],
    )
    submit = SubmitField("Save task")


class DailyGoalForm(FlaskForm):
    daily_goal_minutes = IntegerField(
        "Daily study minutes",
        validators=[DataRequired(), NumberRange(min=5, max=720)],
    )
    daily_goal_tasks = IntegerField(
        "Daily completed tasks target",
        validators=[DataRequired(), NumberRange(min=1, max=50)],
    )
    submit = SubmitField("Update Goals")


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired()])
    new_password = PasswordField(
        "New password",
        validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")],
    )
    confirm_password = PasswordField(
        "Confirm new password",
        validators=[DataRequired(), EqualTo("new_password", message="Passwords do not match.")],
    )
    submit = SubmitField("Update Password")
