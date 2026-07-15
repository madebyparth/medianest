from flask_pymongo import PyMongo
from flask_wtf.csrf import CSRFProtect
from flask import session
from datetime import datetime
from bson.objectid import ObjectId

# Shared extension instances — initialized via init_app() in app.py
mongo = PyMongo()
csrf = CSRFProtect()


def get_db():
    db = mongo.db
    if db is None:
        db = mongo.cx.get_database('medianest')
    return db


def get_user():
    if 'user_id' in session:
        user = get_db().users.find_one({'_id': ObjectId(session['user_id'])})
        if user and user.get('plan') == 'premium' and user.get('premium_until'):
            if datetime.utcnow() > user['premium_until']:
                get_db().users.update_one(
                    {'_id': user['_id']},
                    {'$set': {'plan': 'free_reg'}}
                )
                user['plan'] = 'free_reg'
        return user
    return None
