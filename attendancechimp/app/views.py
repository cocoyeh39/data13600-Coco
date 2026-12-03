"""
views.py — HTTP request handlers for AttendanceChimp.

Each view corresponds to one URL endpoint.  Views receive an HTTP request,
interact with the database via models.py, and return an HTTP response.
"""

from django.shortcuts import render, redirect
from django.http import (HttpResponse, HttpResponseForbidden,
                         HttpResponseBadRequest, JsonResponse)
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.contrib.auth.models import User
from django.contrib.auth import authenticate, login
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import io
import string

from .models import (InstructorProfile, StudentProfile, Course, Lecture,
                     QRCodeUpload, is_instructor, is_student,
                     getUploadsForCourse, decodeQR)
import secrets
from django.utils.dateparse import parse_time

# from .models import (InstructorProfile, StudentProfile, Course, Enrollment,
#                      Lecture, QRCodeUpload, is_instructor, is_student,
#                      getUploadsForCourse)

CDT = ZoneInfo("America/Chicago")


# ---------------------------------------------------------------------------
# HW2  — index, time, sum
# ---------------------------------------------------------------------------

def index(request):
    """
    Render the home page (index.html).
    Pass current time to HW4 (app/templates/app/index.html)
    """

    now = datetime.now(ZoneInfo('America/Chicago'))
    if request.user.is_authenticated:
        user_name = request.user.get_full_name() or request.user.username
    else:
        user_name = None

    context = {
        'current_time': now.strftime('%H:%M'),
        'user_name': user_name,
    }

    return render(request, 'app/index.html', context)

# ---------------------------------------------------------------------------
# HW4  — user creation
# ---------------------------------------------------------------------------
@require_GET
def new(request):
    """
    Display the sign-up form (new.html).

    Accepts GET requests. POST returns an error
    Submits to /app/createUser.
    """
    return render(request, 'app/new.html')

@csrf_exempt
@require_POST
def createUser(request):
    """
    Create a new user account (API endpoint for /app/createUser).

    Accepts only POST requests. Reads email, user_name, password and is_student from the POST data.
    Otherwise creates a Django User plus a StudentProfile (if student exists) or an InstructorProfile,
    Signs the user in, and returns HTTP 200 with a JSON success message.

    csrf_exempt, only accepts POST requests
    """

    email = request.POST.get('email', '').strip()
    user_name = request.POST.get('user_name', '').strip()
    password = request.POST.get('password', '')
    is_student = request.POST.get('is_student', '').lower() in ('1', 'true')

    if not (email and user_name and password):
        return HttpResponseBadRequest('Missing email, user_name or password')
    if User.objects.filter(email=email).exists():
        return HttpResponseBadRequest('Email already registered')
    if User.objects.filter(username=user_name).exists():
        return HttpResponseBadRequest('User name already taken')

    user = User.objects.create_user(
        username=user_name, email=email, password=password)
    if is_student:
        StudentProfile.objects.create(userID=user)
    else:
        InstructorProfile.objects.create(userID=user)

    login(request, user)
    return JsonResponse({'status': 'ok', 'user_name': user_name,
                         'is_student': is_student})

# ---------------------------------------------------------------------------
# HW5  — courses, lectures, QR uploads, dump
# ---------------------------------------------------------------------------

DAY_FIELDS = [('day-mon', 'mon'), ('day-tue', 'tues'), ('day-wed', 'wed'),
              ('day-thu', 'thurs'), ('day-fri', 'fri')]

def unauthorized():
    """Return the standard HTTP 401 response."""
    return HttpResponse('Unauthorized', status=401)


def parse_time_or_none(value):
    """Parse 'HH:MM' (or 'HH:MM:SS') into a time; return None if invalid."""
    try:
        return parse_time(value)
    except ValueError:
        return None


@require_GET
def new_course(request):
    """Display the course-creation form (new_course.html)."""
    return render(request, 'app/new_course.html')

@require_GET
def new_lecture(request):
    """Display the lecture form with a dropdown of existing courses."""
    return render(request, 'app/new_lecture.html',
                  {'courses': Course.objects.all()})

@require_GET
def new_qr_upload(request):
    """Display the QR-code upload form (new_qr_upload.html)."""
    return render(request, 'app/new_qr_upload.html')


@csrf_exempt
@require_POST
def createCourse(request):
    """
    Creates a Course (POST, instructors only).

    Reads course-name, start-time, end-time and any of day-mon..day-fri from
    the POST. Returns 401 if user is not an instructor, 400 if data is missing or 
    invalid, and 200 if a duplicate course name is used.
    """
    if not is_instructor(request.user):
        return unauthorized()

    name = request.POST.get('course-name', '').strip()
    start = parse_time_or_none(request.POST.get('start-time', ''))
    end = parse_time_or_none(request.POST.get('end-time', ''))
    if not name or start is None or end is None:
        return HttpResponseBadRequest('Need course-name, start-time, end-time')

    instructor = InstructorProfile.objects.get(userID=request.user)
    day_flags = {field: (key in request.POST) for key, field in DAY_FIELDS}
    course, created = Course.objects.get_or_create(
        coursename=name,
        defaults={'instructorID': instructor, 'startTime': start,
                  'endTime': end, **day_flags})
    return JsonResponse({'course': course.coursename, 'created': created})

@csrf_exempt
@require_POST
def createLecture(request):
    """
    Create a Lecture for a course (POST, instructors only).

    Reads `choice` (an existing course name) and the optional `qrdata`. If
    qrdata is given it becomes the lecture's QR identifier; otherwise a
    random 16-character letters-and-digits identifier is generated. Returns
    401 unless the user is an instructor, and 400 if the course does not
    exist. Identifiers are unique, so posting an identifier that already
    exists returns the existing lecture instead of crashing.
    """
    if not is_instructor(request.user):
        return unauthorized()

    course = Course.objects.filter(
        coursename=request.POST.get('choice', '').strip()).first()
    if course is None:
        return HttpResponseBadRequest('No such course')

    identifier = request.POST.get('qrdata', '')
    if not identifier:
        chars = string.ascii_letters + string.digits
        identifier = ''.join(secrets.choice(chars) for _ in range(16))

    lecture, created = Lecture.objects.get_or_create(
        QRidentifier=identifier,
        defaults={'courseID': course,
                  'lectureDate': datetime.now(CDT).date()})
    return JsonResponse({'course': lecture.courseID.coursename,
                         'qr_identifier': lecture.QRidentifier,
                         'created': created})


@csrf_exempt
@require_POST
def createQRCodeUpload(request):
    """
    Save and validate an uploaded QR-code image (POST, students only).

    Reads the file field `imageUpload` and decodes it with decodeQR. If the
    decoded text matches a Lecture's QR identifier, the upload is stored
    linked to that lecture and the response is 200. If no QR code is found,
    or no lecture matches, the upload is still stored with no lecture link
    (for auditing) and the response is 400 {"error": "Invalid QR code"}.
    Returns 401 unless the user is a student. The student comes from the
    logged-in user and the timestamp is set by the model.
    """
    if not is_student(request.user):
        return unauthorized()

    image = request.FILES.get('imageUpload')
    if image is None:
        return HttpResponseBadRequest('Missing imageUpload file')

    student = StudentProfile.objects.get(userID=request.user)
    text = decodeQR(image)
    lecture = Lecture.objects.filter(QRidentifier=text).first() if text else None

    QRCodeUpload.objects.create(
        studentID=student, QRidentifier=lecture, QRcodeImage=image)

    if lecture is None:
        return JsonResponse({"error": "Invalid QR code"}, status=400)
    return JsonResponse({"status": "ok"}, status=200)

@require_GET
def dumpUploads(request):
    """
    Return every upload as JSON (GET, instructors only).

    Outputs a list of  dictionaries.
    Returns 401 user is not an instructor.
    """
    if not is_instructor(request.user):
        return unauthorized()

    data = [{'username': u.studentID.userID.username,
             'upload_time': u.time.strftime('%Y-%m-%d %H:%M:%S')}
            for u in QRCodeUpload.objects.select_related('studentID__userID')]
    return JsonResponse(data, safe=False)

# ---------------------------------------------------------------------------
# HW6  — getUploads
# ---------------------------------------------------------------------------

@require_GET
def getUploads(request):
    """
    Return the valid uploads for one course as JSON (GET, instructors only).

    Reads `course` parameter
    Returns 401 unless the user is an instructor, and 400 with an
    error message if course doent exist. Calls getUploadsForCourse
    """
    if not is_instructor(request.user):
        return unauthorized()

    course = request.GET.get('course', '').strip()
    if not course:
        return JsonResponse({"error": "Missing course parameter"}, status=400)

    data = [{'username': u.studentID.userID.username,
             'upload_time': u.time.strftime('%Y-%m-%d %H:%M:%S')}
            for u in getUploadsForCourse(course)]
    return JsonResponse(data, safe=False)



