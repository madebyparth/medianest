from flask_pymongo import PyMongo
from flask_wtf.csrf import CSRFProtect
from flask import g, session
from datetime import datetime, timezone
from bson.objectid import ObjectId
mongo = PyMongo()
csrf = CSRFProtect()


def get_db():
    db = mongo.db
    if db is None:
        db = mongo.cx.get_database('medianest')
    return db


def get_user():
    user_id = session.get('user_id')
    if not ObjectId.is_valid(user_id):
        return None
    if getattr(g, 'browser_user_id', None) != user_id:
        g.browser_user = refresh_user_plan(get_db().users.find_one({'_id': ObjectId(user_id)}))
        g.browser_user_id = user_id
    return g.browser_user


def refresh_user_plan(user):
    if not user or user.get('plan') != 'premium':
        return user
    expiry = user.get('premium_until')
    if not expiry:
        return user
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) < expiry:
        return user
    scope = {'_id': user['_id'], 'plan': 'premium', 'premium_until': expiry}
    if not get_db().users.update_one(scope, {'$set': {'plan': 'free_reg'}}).matched_count:
        return get_db().users.find_one({'_id': user['_id']})
    user['plan'] = 'free_reg'
    return user
