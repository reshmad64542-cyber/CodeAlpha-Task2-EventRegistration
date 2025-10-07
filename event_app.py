from flask import Flask, request, jsonify, abort
from flask_pymongo import PyMongo
from bson.objectid import ObjectId
import logging

# Set up logging for better error visibility
logging.basicConfig(level=logging.INFO)

# --- 1. Initialize the Flask Application ---
app = Flask(__name__)

# --- 2. Configure MongoDB (CRITICAL: Using Local MongoDB Server) ---
# This URI is for a local MongoDB Community Server running on the default port.
app.config["MONGO_URI"] = "mongodb://localhost:27017/event_registration_db"

try:
    mongo = PyMongo(app)
    # Define collections
    events_collection = mongo.db.events
    registrations_collection = mongo.db.registrations
    logging.info("MongoDB connection successful using local URI.")
except Exception as e:
    logging.error(f"Failed to initialize PyMongo with local URI: {e}")
    # Abort if database connection fails at startup
    events_collection = None 
    registrations_collection = None


# --- 3. Home Route (Status Check) ---
@app.route('/')
def home():
    if events_collection is None:
        return "Backend is running, but MongoDB connection failed. Check server status.", 503
    return "Event Registration Backend is running. Use /api/events for management.", 200

# ====================================================================
# A. EVENT MANAGEMENT (CRUD - ALL 5 ENDPOINTS)
# ====================================================================

# --- POST: Create a New Event (C) ---
@app.route('/api/events', methods=['POST'])
def create_event():
    """Allows an admin to create a new event."""
    try:
        data = request.get_json()
        required_fields = ['title', 'date', 'location', 'description', 'capacity']

        if not all(field in data for field in required_fields):
            return jsonify({'error': 'Missing one or more required fields.'}), 400

        # Ensure capacity is a valid positive integer
        try:
            capacity = int(data['capacity'])
            if capacity <= 0:
                return jsonify({'error': 'Capacity must be a positive number.'}), 400
            data['capacity'] = capacity
        except ValueError:
            return jsonify({'error': 'Capacity must be an integer.'}), 400

        result = events_collection.insert_one(data)
        
        response = {
            'message': 'Event created successfully',
            'event_id': str(result.inserted_id),
            'title': data['title']
        }
        return jsonify(response), 201

    except Exception as e:
        app.logger.error(f"Error creating event: {e}")
        return jsonify({'error': 'Internal server error during event creation.'}), 500

# Helper function to process event details and add registration count
def _process_event(event):
    """Converts ObjectId and adds registered_count to an event dictionary."""
    if event:
        event['_id'] = str(event['_id'])
        # Count current registrations for this event
        event['registered_count'] = registrations_collection.count_documents(
            {"event_id": ObjectId(event['_id'])}
        )
    return event

# --- GET: Retrieve All Events (R) ---
@app.route('/api/events', methods=['GET'])
def list_events():
    """Lists all available events, including current registration count."""
    event_list = [
        _process_event(event) for event in events_collection.find({})
    ]
    return jsonify(event_list), 200

# --- GET: Retrieve Single Event (R) ---
@app.route('/api/events/<event_id>', methods=['GET'])
def get_event(event_id):
    """Retrieves a single event by ID."""
    try:
        event = events_collection.find_one({"_id": ObjectId(event_id)})
    except:
        return jsonify({'error': 'Invalid Event ID format.'}), 400

    if event:
        return jsonify(_process_event(event)), 200
    return jsonify({'error': 'Event not found.'}), 404

# --- PUT: Update an Event (U) ---
@app.route('/api/events/<event_id>', methods=['PUT'])
def update_event(event_id):
    """Updates an existing event."""
    try:
        update_data = request.get_json()
        
        # Check if the event exists
        event = events_collection.find_one({"_id": ObjectId(event_id)})
        if not event:
            return jsonify({'error': 'Event not found.'}), 404

        # Capacity check logic (if capacity is being updated)
        if 'capacity' in update_data:
            try:
                new_capacity = int(update_data['capacity'])
            except ValueError:
                return jsonify({'error': 'Capacity must be an integer.'}), 400
                
            registered_count = registrations_collection.count_documents(
                {"event_id": ObjectId(event_id)}
            )
            
            if new_capacity < registered_count:
                return jsonify({'error': f'Cannot lower capacity below current registered count ({registered_count}).'}), 400
            
            update_data['capacity'] = new_capacity # Ensure it's stored as an integer
        
        # Remove _id from update data if present, as it cannot be modified
        update_data.pop('_id', None)
        
        # Perform the update
        events_collection.update_one(
            {"_id": ObjectId(event_id)}, 
            {"$set": update_data}
        )
        
        return jsonify({'message': 'Event updated successfully.'}), 200

    except Exception as e:
        app.logger.error(f"Error updating event: {e}")
        return jsonify({'error': 'Internal server error or invalid ID.'}), 500

# --- DELETE: Delete an Event (D) ---
@app.route('/api/events/<event_id>', methods=['DELETE'])
def delete_event(event_id):
    """Deletes an event and all associated registrations."""
    try:
        # 1. Check if the event exists
        event_result = events_collection.delete_one({"_id": ObjectId(event_id)})
        
        if event_result.deleted_count == 0:
            return jsonify({'error': 'Event not found.'}), 404
            
        # 2. Delete all associated registrations
        registrations_result = registrations_collection.delete_many(
            {"event_id": ObjectId(event_id)}
        )
        
        return jsonify({
            'message': 'Event deleted successfully.',
            'registrations_removed': registrations_result.deleted_count
        }), 200

    except Exception as e:
        app.logger.error(f"Error deleting event: {e}")
        return jsonify({'error': 'Internal server error or invalid ID.'}), 500


# ====================================================================
# B. REGISTRATION MANAGEMENT (2 ENDPOINTS)
# ====================================================================

# --- POST: Register for an Event ---
@app.route('/api/events/<event_id>/register', methods=['POST'])
def register_for_event(event_id):
    """Registers a user for a specific event, checking capacity."""
    data = request.get_json()
    if not data or 'user_name' not in data or 'user_email' not in data:
        return jsonify({'error': 'Missing user_name or user_email in request body.'}), 400

    try:
        # 1. Check if the event exists
        event = events_collection.find_one({"_id": ObjectId(event_id)})
        if not event:
            return jsonify({'error': 'Event not found.'}), 404

        # 2. Check for duplicate registration by email
        existing_registration = registrations_collection.find_one({
            "event_id": ObjectId(event_id),
            "user_email": data['user_email']
        })
        if existing_registration:
            return jsonify({'error': 'User is already registered for this event.'}), 409 # Conflict

        # 3. Check Capacity
        registered_count = registrations_collection.count_documents({"event_id": ObjectId(event_id)})
        if registered_count >= event.get('capacity', 0):
            return jsonify({'error': 'Event is full. Registration closed.'}), 403 # Forbidden

        # 4. Perform Registration
        registration_data = {
            "event_id": ObjectId(event_id),
            "user_name": data['user_name'],
            "user_email": data['user_email']
        }
        result = registrations_collection.insert_one(registration_data)

        return jsonify({
            'message': 'Registration successful.',
            'registration_id': str(result.inserted_id)
        }), 201

    except Exception as e:
        app.logger.error(f"Error during registration: {e}")
        return jsonify({'error': 'Internal server error or invalid ID.'}), 500

# --- DELETE: Cancel Registration ---
@app.route('/api/events/<event_id>/register', methods=['DELETE'])
def cancel_registration(event_id):
    """Cancels a user's registration for an event based on email."""
    data = request.get_json()
    if not data or 'user_email' not in data:
        return jsonify({'error': 'Missing user_email in request body.'}), 400
        
    try:
        # 1. Check if the event exists
        event = events_collection.find_one({"_id": ObjectId(event_id)})
        if not event:
            return jsonify({'error': 'Event not found.'}), 404

        # 2. Delete the registration entry
        result = registrations_collection.delete_one({
            "event_id": ObjectId(event_id),
            "user_email": data['user_email']
        })
        
        if result.deleted_count == 0:
            return jsonify({'error': 'Registration not found for this email and event.'}), 404
            
        return jsonify({'message': 'Registration cancelled successfully.'}), 200

    except Exception as e:
        app.logger.error(f"Error during cancellation: {e}")
        return jsonify({'error': 'Internal server error or invalid ID.'}), 500


# --- 4. Run Block ---
if __name__ == '__main__':
    # We use port 5001 to avoid conflicting with your Task 1 app running on 5000
    app.run(debug=True, port=5001)
