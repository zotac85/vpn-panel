from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, Boolean, Float
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    telegram_id = Column(Integer, unique=True, index=True)
    client_name = Column(String, nullable=True)
    token = Column(String, unique=True, index=True)
    expires_at = Column(DateTime)
    plan = Column(String, default="test")
    trial_used = Column(Boolean, default=False)
    last_trial_at = Column(DateTime)
    last_msg_id = Column(Integer)
    drive_file_id = Column(String, nullable=True)
    balance = Column(Float, default=0.0)

class Transaction(Base):
    __tablename__ = 'transactions'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True)
    amount = Column(Float)
    type = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

class Sponsor(Base):
    __tablename__ = 'sponsors'
    id = Column(Integer, primary_key=True)
    channel_id = Column(String, unique=True)
    channel_link = Column(String)
    title = Column(String)
    status = Column(String, default='ok')

class SourceChannel(Base):
    __tablename__ = 'source_channels'
    id = Column(Integer, primary_key=True)
    channel_id = Column(String, unique=True)
    title = Column(String)
    status = Column(String, default='ok')
